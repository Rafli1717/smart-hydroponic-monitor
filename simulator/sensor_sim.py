import os
import random
import threading
import time
from datetime import datetime, timezone
import requests
from dotenv import load_dotenv

load_dotenv()

SERVER_URL = f"http://{os.getenv('APP_HOST', '127.0.0.1')}:{os.getenv('APP_PORT', '8000')}"
API_KEY = os.getenv("DEVICE_API_KEY", "hydro-secret-key-2026")
DEVICE_ID = "HYDRO-NODE-01"

state = {
    "seq_id": 1,
    "ph": 6.14,
    "tds_ppm": 880,
    "water_level_pct": 71.3,
    "water_temp_c": 24.5,
    "nutrient_valve_open": False,
    "water_refill_open": False,
    "interval_sec": 2.0,
    "paused": False,
    "running": True,
}


def sync_initial_state():
    try:
        res = requests.get(f"{SERVER_URL}/api/v1/readings", params={"device_id": DEVICE_ID, "limit": 1}, timeout=2)
        if res.status_code == 200:
            readings = res.json().get("readings", [])
            if readings:
                last = readings[-1]
                state["seq_id"] = last["seq_id"] + 1
                state["ph"] = last["ph"]
                state["tds_ppm"] = last["tds_ppm"]
                state["water_level_pct"] = last["water_level_pct"]
                state["water_temp_c"] = last["water_temp_c"]
    except requests.RequestException:
        pass


def build_payload(seq_id: int) -> dict:
    return {
        "device_id": DEVICE_ID,
        "seq_id": seq_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "metrics": {
            "ph": round(state["ph"], 2),
            "tds_ppm": int(state["tds_ppm"]),
            "water_level_pct": round(state["water_level_pct"], 1),
            "water_temp_c": round(state["water_temp_c"], 1),
        },
        "actuator_state": {
            "nutrient_valve_open": state["nutrient_valve_open"],
            "water_refill_open": state["water_refill_open"],
        },
    }


def step_physics():
    state["ph"] = max(4.5, min(8.0, state["ph"] + random.uniform(-0.04, 0.05)))
    state["water_temp_c"] = max(20.0, min(32.0, state["water_temp_c"] + random.uniform(-0.1, 0.1)))

    if state["nutrient_valve_open"]:
        state["tds_ppm"] += random.randint(90, 130)
        if state["tds_ppm"] >= 1050:
            state["nutrient_valve_open"] = False
    else:
        state["tds_ppm"] = max(300, state["tds_ppm"] - random.randint(2, 6))

    if state["water_refill_open"]:
        state["water_level_pct"] = min(95.0, state["water_level_pct"] + 7.5)
        if state["water_level_pct"] >= 85.0:
            state["water_refill_open"] = False
    else:
        state["water_level_pct"] = max(10.0, state["water_level_pct"] - 0.3)


def telemetry_loop():
    while state["running"]:
        if state["paused"]:
            time.sleep(0.5)
            continue

        step_physics()
        payload = build_payload(state["seq_id"])

        try:
            res = requests.post(
                f"{SERVER_URL}/api/v1/telemetry",
                json=payload,
                headers={"X-API-Key": API_KEY},
                timeout=3,
            )
            if res.status_code == 200:
                body = res.json()
                desired = body.get("desired_actuators", {})
                if desired.get("nutrient_valve_open"):
                    state["nutrient_valve_open"] = True
                if desired.get("water_refill_open"):
                    state["water_refill_open"] = True
                state["seq_id"] += 1
            else:
                print(f"\n[WARN] Server merespons {res.status_code}: {res.text}")
        except requests.RequestException as err:
            print(f"\n[ERR] Gagal terhubung ke backend: {err}")

        time.sleep(state["interval_sec"])


def test_invalid_payload():
    print("\n--- Menguji Payload Tidak Valid (pH negatif & level air > 100%) ---")
    bad_payload = {
        "device_id": DEVICE_ID,
        "seq_id": 99999,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "metrics": {"ph": -3.5, "tds_ppm": 900, "water_level_pct": 145.0, "water_temp_c": 24.0},
        "actuator_state": {"nutrient_valve_open": False, "water_refill_open": False},
    }
    res = requests.post(f"{SERVER_URL}/api/v1/telemetry", json=bad_payload, headers={"X-API-Key": API_KEY})
    print(f"Status HTTP: {res.status_code} | Respons: {res.json()}\n")


def test_duplicate_seq():
    dup_seq = max(1, state["seq_id"] - 1)
    print(f"\n--- Menguji Paket Duplikat (seq_id={dup_seq}) ---")
    payload = build_payload(dup_seq)
    res = requests.post(f"{SERVER_URL}/api/v1/telemetry", json=payload, headers={"X-API-Key": API_KEY})
    print(f"Status HTTP: {res.status_code} | Respons: {res.json()}\n")


def test_unauthorized_key():
    print("\n--- Menguji Keamanan API Key Tidak Valid ---")
    payload = build_payload(state["seq_id"])
    res = requests.post(f"{SERVER_URL}/api/v1/telemetry", json=payload, headers={"X-API-Key": "KEY-SALAH"})
    print(f"Status HTTP: {res.status_code} | Respons: {res.json()}\n")


if __name__ == "__main__":
    sync_initial_state()
    t = threading.Thread(target=telemetry_loop, daemon=True)
    t.start()

    print("=== SIMULATOR SENSOR HIDROPONIK AKTIF (HYDRO-NODE-01) ===")
    while state["running"]:
        print(
            "\nPilih Skenario Uji:\n"
            "  [1] Mode Normal (interval 2 detik)\n"
            "  [2] Simulasi Gangguan: Delay / Degraded (interval 8 detik)\n"
            "  [3] Simulasi Gangguan: Putus Koneksi / Offline (jeda 18 detik)\n"
            "  [4] Uji Validasi Skema: Kirim Payload Tidak Valid\n"
            "  [5] Uji Ketahanan: Kirim Paket Duplikat (seq_id sama)\n"
            "  [6] Uji Keamanan: Kirim API Key Salah\n"
            "  [0] Keluar"
        )
        choice = input("Masukkan pilihan: ").strip()
        if choice == "1":
            state["paused"] = False
            state["interval_sec"] = 2.0
            print(">> Mode NORMAL aktif (kirim tiap 2 detik).")
        elif choice == "2":
            state["paused"] = False
            state["interval_sec"] = 8.0
            print(">> Mode DELAYED aktif (kirim tiap 8 detik - cek badge kuning di UI).")
        elif choice == "3":
            state["paused"] = True
            print(">> Koneksi diputus selama 18 detik (cek badge merah OFFLINE di UI)...")
            time.sleep(18)
            state["paused"] = False
            print(">> Koneksi pulih kembali ke mode normal!")
        elif choice == "4":
            test_invalid_payload()
        elif choice == "5":
            test_duplicate_seq()
        elif choice == "6":
            test_unauthorized_key()
        elif choice == "0":
            state["running"] = False
            print("Simulator dihentikan.")