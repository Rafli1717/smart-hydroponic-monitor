import os
import sqlite3
from datetime import datetime, timezone, timedelta
from typing import Optional
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

load_dotenv()

APP_HOST = os.getenv("APP_HOST", "127.0.0.1")
APP_PORT = int(os.getenv("APP_PORT", "8000"))
DEVICE_API_KEY = os.getenv("DEVICE_API_KEY", "hydro-secret-key-2026")
DB_PATH = os.getenv("DB_PATH", "hydroponic.db")

app = FastAPI(title="Smart Hydroponic Nutrient & Water Monitor API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL;")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS sensor_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT NOT NULL,
            seq_id INTEGER NOT NULL,
            timestamp TEXT NOT NULL,
            received_at TEXT NOT NULL,
            ph REAL NOT NULL,
            tds_ppm INTEGER NOT NULL,
            water_level_pct REAL NOT NULL,
            water_temp_c REAL NOT NULL,
            nutrient_valve_open INTEGER NOT NULL,
            water_refill_open INTEGER NOT NULL,
            UNIQUE(device_id, seq_id)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS device_config (
            device_id TEXT PRIMARY KEY,
            ph_min REAL NOT NULL,
            ph_max REAL NOT NULL,
            tds_min INTEGER NOT NULL,
            tds_max INTEGER NOT NULL,
            water_level_min REAL NOT NULL,
            cmd_nutrient_valve INTEGER NOT NULL DEFAULT 0,
            cmd_water_refill INTEGER NOT NULL DEFAULT 0
        )
    """)
    cur.execute("""
        INSERT OR IGNORE INTO device_config
        (device_id, ph_min, ph_max, tds_min, tds_max, water_level_min, cmd_nutrient_valve, cmd_water_refill)
        VALUES ('HYDRO-NODE-01', 5.5, 6.5, 800, 1200, 30.0, 0, 0)
    """)

    cur.execute("SELECT COUNT(*) FROM sensor_readings WHERE device_id = 'HYDRO-NODE-01'")
    if cur.fetchone()[0] == 0:
        now = datetime.now(timezone.utc)
        seed_samples = [
            (1, 5.82, 790, 74.0, 24.1),
            (2, 5.86, 805, 73.7, 24.1),
            (3, 5.91, 815, 73.4, 24.2),
            (4, 5.95, 830, 73.1, 24.2),
            (5, 6.01, 845, 72.8, 24.3),
            (6, 5.98, 840, 72.5, 24.3),
            (7, 6.04, 855, 72.2, 24.4),
            (8, 6.08, 870, 71.9, 24.4),
            (9, 6.11, 865, 71.6, 24.5),
            (10, 6.14, 880, 71.3, 24.5),
        ]
        for seq_id, ph, tds, water, temp in seed_samples:
            ts = (now - timedelta(seconds=(10 - seq_id) * 2)).isoformat()
            cur.execute("""
                INSERT INTO sensor_readings (
                    device_id, seq_id, timestamp, received_at,
                    ph, tds_ppm, water_level_pct, water_temp_c,
                    nutrient_valve_open, water_refill_open
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0)
            """, ("HYDRO-NODE-01", seq_id, ts, ts, ph, tds, water, temp))

    conn.commit()
    conn.close()


init_db()


class MetricsPayload(BaseModel):
    ph: float = Field(..., ge=0.0, le=14.0, description="Kadar pH air (0-14)")
    tds_ppm: int = Field(..., ge=0, le=5000, description="Kepekatan nutrisi PPM (0-5000)")
    water_level_pct: float = Field(..., ge=0.0, le=100.0, description="Persentase volume tangki (0-100%)")
    water_temp_c: float = Field(..., ge=-5.0, le=60.0, description="Suhu air dalam Celcius")


class ActuatorStatePayload(BaseModel):
    nutrient_valve_open: bool = False
    water_refill_open: bool = False


class TelemetryPayload(BaseModel):
    device_id: str = Field(..., min_length=3, max_length=50)
    seq_id: int = Field(..., ge=1)
    timestamp: str
    metrics: MetricsPayload
    actuator_state: ActuatorStatePayload


class ThresholdConfigUpdate(BaseModel):
    ph_min: float = Field(..., ge=0.0, le=14.0)
    ph_max: float = Field(..., ge=0.0, le=14.0)
    tds_min: int = Field(..., ge=0, le=5000)
    tds_max: int = Field(..., ge=0, le=5000)
    water_level_min: float = Field(..., ge=0.0, le=100.0)


class ControlCommandUpdate(BaseModel):
    cmd_nutrient_valve: Optional[bool] = None
    cmd_water_refill: Optional[bool] = None


def verify_device_key(x_api_key: str = Header(None)):
    if x_api_key != DEVICE_API_KEY:
        raise HTTPException(status_code=401, detail="Unauthorized: Invalid or missing X-API-Key")
    return x_api_key


@app.post("/api/v1/telemetry")
def ingest_telemetry(payload: TelemetryPayload, _: str = Depends(verify_device_key)):
    try:
        datetime.fromisoformat(payload.timestamp.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid ISO-8601 timestamp format")

    conn = get_db()
    cur = conn.cursor()
    received_at = datetime.now(timezone.utc).isoformat()

    try:
        cur.execute("""
            INSERT INTO sensor_readings (
                device_id, seq_id, timestamp, received_at,
                ph, tds_ppm, water_level_pct, water_temp_c,
                nutrient_valve_open, water_refill_open
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            payload.device_id,
            payload.seq_id,
            payload.timestamp,
            received_at,
            payload.metrics.ph,
            payload.metrics.tds_ppm,
            payload.metrics.water_level_pct,
            payload.metrics.water_temp_c,
            int(payload.actuator_state.nutrient_valve_open),
            int(payload.actuator_state.water_refill_open),
        ))
        conn.commit()
        ingest_status = "accepted"
    except sqlite3.IntegrityError:
        ingest_status = "duplicate_ignored"

    cur.execute("SELECT * FROM device_config WHERE device_id = ?", (payload.device_id,))
    cfg = cur.fetchone()
    if not cfg:
        cur.execute("""
            INSERT INTO device_config
            (device_id, ph_min, ph_max, tds_min, tds_max, water_level_min, cmd_nutrient_valve, cmd_water_refill)
            VALUES (?, 5.5, 6.5, 800, 1200, 30.0, 0, 0)
        """, (payload.device_id,))
        conn.commit()
        cur.execute("SELECT * FROM device_config WHERE device_id = ?", (payload.device_id,))
        cfg = cur.fetchone()

    if cfg["cmd_nutrient_valve"] == 1 and not payload.actuator_state.nutrient_valve_open and payload.metrics.tds_ppm >= cfg["tds_min"]:
        cur.execute("UPDATE device_config SET cmd_nutrient_valve = 0 WHERE device_id = ?", (payload.device_id,))
        conn.commit()
    if cfg["cmd_water_refill"] == 1 and not payload.actuator_state.water_refill_open and payload.metrics.water_level_pct >= 80.0:
        cur.execute("UPDATE device_config SET cmd_water_refill = 0 WHERE device_id = ?", (payload.device_id,))
        conn.commit()

    cur.execute("SELECT * FROM device_config WHERE device_id = ?", (payload.device_id,))
    latest_cfg = cur.fetchone()
    conn.close()

    return {
        "status": ingest_status,
        "seq_id": payload.seq_id,
        "desired_actuators": {
            "nutrient_valve_open": bool(latest_cfg["cmd_nutrient_valve"]),
            "water_refill_open": bool(latest_cfg["cmd_water_refill"]),
        },
        "thresholds": {
            "ph_min": latest_cfg["ph_min"],
            "ph_max": latest_cfg["ph_max"],
            "tds_min": latest_cfg["tds_min"],
            "tds_max": latest_cfg["tds_max"],
            "water_level_min": latest_cfg["water_level_min"],
        },
    }


@app.get("/api/v1/readings")
def get_readings(device_id: str = "HYDRO-NODE-01", limit: int = 25):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        SELECT * FROM sensor_readings
        WHERE device_id = ?
        ORDER BY id DESC
        LIMIT ?
    """, (device_id, limit))
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    rows.reverse()
    return {"device_id": device_id, "count": len(rows), "readings": rows}


@app.get("/api/v1/config")
def get_config(device_id: str = "HYDRO-NODE-01"):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM device_config WHERE device_id = ?", (device_id,))
    row = cur.fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Device not found")
    return dict(row)


@app.post("/api/v1/config")
def update_config(cfg: ThresholdConfigUpdate, device_id: str = "HYDRO-NODE-01"):
    if cfg.ph_min >= cfg.ph_max or cfg.tds_min >= cfg.tds_max:
        raise HTTPException(status_code=422, detail="Nilai minimum harus lebih kecil dari nilai maksimum")
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        UPDATE device_config
        SET ph_min = ?, ph_max = ?, tds_min = ?, tds_max = ?, water_level_min = ?
        WHERE device_id = ?
    """, (cfg.ph_min, cfg.ph_max, cfg.tds_min, cfg.tds_max, cfg.water_level_min, device_id))
    conn.commit()
    conn.close()
    return {"status": "config_updated"}


@app.post("/api/v1/control")
def send_control(cmd: ControlCommandUpdate, device_id: str = "HYDRO-NODE-01"):
    conn = get_db()
    cur = conn.cursor()
    if cmd.cmd_nutrient_valve is not None:
        cur.execute("UPDATE device_config SET cmd_nutrient_valve = ? WHERE device_id = ?",
                    (int(cmd.cmd_nutrient_valve), device_id))
    if cmd.cmd_water_refill is not None:
        cur.execute("UPDATE device_config SET cmd_water_refill = ? WHERE device_id = ?",
                    (int(cmd.cmd_water_refill), device_id))
    conn.commit()
    conn.close()
    return {"status": "command_queued"}


static_dir = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(static_dir, exist_ok=True)
app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.get("/")
def serve_ui():
    index_path = os.path.join(static_dir, "index.html")
    if not os.path.exists(index_path):
        return {"message": "Backend aktif! Silakan isi backend/static/index.html untuk UI."}
    return FileResponse(index_path)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=APP_HOST, port=APP_PORT)