"""
attribution/live_ais_daemon.py — SIH26143 Attribution Subsystem

Persistent Live AIS Streamer & Local Spatial Database:
Connects to wss://stream.aisstream.io/v0/stream and continuously streams real-time
AIS position reports for vessels across the Indian EEZ and Arabian Sea corridor into
a local SQLite database (data/live_ais.db) with WAL mode and spatial-temporal indexing.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv

logger = logging.getLogger("live_ais_daemon")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

AISSTREAM_URL = "wss://stream.aisstream.io/v0/stream"

# Project root resolution
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = _PROJECT_ROOT / "data" / "live_ais.db"


def _get_con(db_path: Path = DB_PATH, timeout: float = 15.0) -> sqlite3.Connection:
    """Creates a connection configured with WAL mode and 10s busy timeout."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path), timeout=timeout)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL;")
    con.execute("PRAGMA busy_timeout=10000;")
    con.execute("PRAGMA synchronous=NORMAL;")
    con.execute("PRAGMA foreign_keys=ON;")
    return con


def normalize_timestamp(raw_ts: Optional[str]) -> str:
    """Normalizes raw AIS timestamp strings to standard ISO 8601 UTC."""
    if not raw_ts:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    raw_ts = str(raw_ts).strip()
    if " +0000 UTC" in raw_ts or " UTC" in raw_ts:
        clean = raw_ts.replace(" +0000 UTC", "").replace(" UTC", "").strip()
        parts = clean.split(" ")
        if len(parts) == 2:
            d_part, t_part = parts
            if "." in t_part:
                t_sec, t_frac = t_part.split(".", 1)
                iso_str = f"{d_part}T{t_sec}.{t_frac[:6].ljust(6, '0')}+00:00"
            else:
                iso_str = f"{d_part}T{t_part}+00:00"
            try:
                dt = datetime.fromisoformat(iso_str).astimezone(timezone.utc)
                return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                pass
    try:
        dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00")).astimezone(timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        pass
    if len(raw_ts) >= 19 and raw_ts[4] == "-" and raw_ts[7] == "-" and raw_ts[10] == " ":
        return raw_ts[:10] + "T" + raw_ts[11:19] + "Z"
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def init_db(db_path: Path = DB_PATH) -> sqlite3.Connection:
    """Initializes the SQLite database with WAL mode and high-performance indexes."""
    con = _get_con(db_path)
    con.execute("""
        CREATE TABLE IF NOT EXISTS ais_pings (
            mmsi TEXT,
            timestamp TEXT,
            lat REAL,
            lon REAL,
            sog REAL,
            cog REAL,
            heading REAL,
            ship_name TEXT,
            vessel_type INTEGER,
            PRIMARY KEY (mmsi, timestamp)
        );
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS vessel_static (
            mmsi TEXT PRIMARY KEY,
            imo TEXT,
            callsign TEXT,
            ship_name TEXT,
            vessel_type INTEGER,
            draught REAL,
            dimension_length REAL,
            dimension_width REAL,
            destination TEXT,
            last_updated TEXT
        );
    """)
    con.execute("CREATE INDEX IF NOT EXISTS idx_ais_time_space ON ais_pings(timestamp, lat, lon);")
    con.execute("CREATE INDEX IF NOT EXISTS idx_ais_mmsi_time ON ais_pings(mmsi, timestamp);")
    con.execute("CREATE INDEX IF NOT EXISTS idx_ais_space_time ON ais_pings(lat, lon, timestamp);")
    con.commit()
    return con


def insert_pings_batch(pings: List[Dict[str, Any]], db_path: Path = DB_PATH) -> int:
    """Inserts a batch of parsed AIS position reports into the database."""
    if not pings:
        return 0
    con = _get_con(db_path)
    try:
        cursor = con.cursor()
        cursor.executemany("""
            INSERT OR IGNORE INTO ais_pings 
            (mmsi, timestamp, lat, lon, sog, cog, heading, ship_name, vessel_type)
            VALUES (:mmsi, :timestamp, :lat, :lon, :sog, :cog, :heading, :ship_name, :vessel_type);
        """, pings)
        con.commit()
        return cursor.rowcount
    finally:
        con.close()


def insert_static_batch(records: List[Dict[str, Any]], db_path: Path = DB_PATH) -> int:
    """Upserts static vessel metadata into vessel_static table."""
    if not records:
        return 0
    con = _get_con(db_path)
    try:
        cursor = con.cursor()
        cursor.executemany("""
            INSERT INTO vessel_static
            (mmsi, imo, callsign, ship_name, vessel_type, draught, dimension_length, dimension_width, destination, last_updated)
            VALUES (:mmsi, :imo, :callsign, :ship_name, :vessel_type, :draught, :dimension_length, :dimension_width, :destination, :last_updated)
            ON CONFLICT(mmsi) DO UPDATE SET
                imo = COALESCE(excluded.imo, vessel_static.imo),
                callsign = COALESCE(excluded.callsign, vessel_static.callsign),
                ship_name = COALESCE(excluded.ship_name, vessel_static.ship_name),
                vessel_type = COALESCE(excluded.vessel_type, vessel_static.vessel_type),
                draught = COALESCE(excluded.draught, vessel_static.draught),
                dimension_length = COALESCE(excluded.dimension_length, vessel_static.dimension_length),
                dimension_width = COALESCE(excluded.dimension_width, vessel_static.dimension_width),
                destination = COALESCE(excluded.destination, vessel_static.destination),
                last_updated = excluded.last_updated;
        """, records)
        con.commit()
        return cursor.rowcount
    finally:
        con.close()


def query_vessels_in_window(
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    start_time: str,
    end_time: str,
    db_path: Path = DB_PATH,
) -> List[Dict[str, Any]]:
    """Queries all AIS pings within the spatial-temporal window."""
    if not db_path.exists():
        return []
    con = _get_con(db_path)
    try:
        cur = con.cursor()
        cur.execute("""
            SELECT mmsi, timestamp, lat, lon, sog, cog, heading, ship_name, vessel_type
            FROM ais_pings
            WHERE lon BETWEEN ? AND ?
              AND lat BETWEEN ? AND ?
              AND timestamp BETWEEN ? AND ?
            ORDER BY mmsi, timestamp ASC;
        """, (min_lon, max_lon, min_lat, max_lat, start_time, end_time))
        rows = cur.fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def query_vessel_track(mmsi: str, start_time: str, end_time: str, db_path: Path = DB_PATH) -> List[Dict[str, Any]]:
    """Queries all AIS pings for a specific vessel MMSI."""
    if not db_path.exists():
        return []
    con = _get_con(db_path)
    try:
        cur = con.cursor()
        cur.execute("""
            SELECT timestamp, lat, lon, sog, cog, heading, ship_name
            FROM ais_pings
            WHERE mmsi = ?
              AND timestamp BETWEEN ? AND ?
            ORDER BY timestamp ASC;
        """, (str(mmsi), start_time, end_time))
        rows = cur.fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


async def run_ais_daemon(
    api_key: Optional[str] = None,
    duration_seconds: Optional[int] = None,
    db_path: Path = DB_PATH,
    bounding_boxes: Optional[List[List[List[float]]]] = None,
):
    """
    Main asynchronous loop connecting to AISstream WebSocket.
    Automatically reconnects on disconnect with exponential backoff.
    """
    import websockets

    if not api_key:
        try:
            from dotenv import load_dotenv
            load_dotenv(_PROJECT_ROOT / ".env")
        except ImportError:
            env_file = _PROJECT_ROOT / ".env"
            if env_file.exists():
                with env_file.open("r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line and not line.startswith("#") and "=" in line:
                            k, v = line.split("=", 1)
                            k, v = k.strip(), v.strip().strip("'\"")
                            if k and k not in os.environ:
                                os.environ[k] = v
        api_key = os.getenv("AISSTREAM_API_KEY")

    if not api_key:
        logger.error("No AISSTREAM_API_KEY found in environment or .env file.")
        return

    init_db(db_path)

    # AISstream requires [[lat1, lon1], [lat2, lon2]] order
    if not bounding_boxes:
        bounding_boxes = [
            [[-10.0, 42.0], [30.0, 105.0]]  # Greater Indian Ocean Region (IOR) & Indo-Pacific Energy Corridor
        ]

    subscribe_msg = {
        "APIKey": api_key,
        "BoundingBoxes": bounding_boxes,
        "FilterMessageTypes": ["PositionReport", "ShipStaticData"],
    }

    start_loop = datetime.now(timezone.utc)
    batch: List[Dict[str, Any]] = []
    static_batch: List[Dict[str, Any]] = []
    backoff = 2

    logger.info("Starting Persistent Live AIS Streamer for Greater Indian Ocean Region (%s)...", db_path)

    while True:
        try:
            async with websockets.connect(AISSTREAM_URL, ping_interval=20, ping_timeout=20) as ws:
                logger.info("Connected to AISstream.io! Sending subscription message...")
                await ws.send(json.dumps(subscribe_msg))
                backoff = 2  # Reset backoff on successful connection

                while True:
                    if duration_seconds:
                        elapsed = (datetime.now(timezone.utc) - start_loop).total_seconds()
                        if elapsed >= duration_seconds:
                            if batch:
                                insert_pings_batch(batch, db_path)
                            if static_batch:
                                insert_static_batch(static_batch, db_path)
                            logger.info("AIS daemon completed requested duration of %ds.", duration_seconds)
                            return

                    msg_raw = await asyncio.wait_for(ws.recv(), timeout=30)
                    msg = json.loads(msg_raw)

                    msg_type = msg.get("MessageType")
                    meta = msg.get("MetaData", {})

                    if msg_type == "PositionReport":
                        pos_data = msg.get("Message", {}).get("PositionReport", {})
                        if pos_data:
                            mmsi = str(meta.get("MMSI") or pos_data.get("UserID", ""))
                            raw_ts = meta.get("time_utc")
                            ts = normalize_timestamp(raw_ts)
                            lat = float(pos_data.get("Latitude") if pos_data.get("Latitude") is not None else meta.get("latitude", 0.0))
                            lon = float(pos_data.get("Longitude") if pos_data.get("Longitude") is not None else meta.get("longitude", 0.0))
                            sog = float(pos_data.get("Sog", 0.0))
                            cog = float(pos_data.get("Cog", 0.0))
                            heading = float(pos_data.get("TrueHeading", 511.0))
                            ship_name = str(meta.get("ShipName", "")).strip()

                            if mmsi and -90 <= lat <= 90 and -180 <= lon <= 180 and (lat != 0.0 or lon != 0.0):
                                batch.append({
                                    "mmsi": mmsi,
                                    "timestamp": ts,
                                    "lat": lat,
                                    "lon": lon,
                                    "sog": sog,
                                    "cog": cog,
                                    "heading": heading,
                                    "ship_name": ship_name,
                                    "vessel_type": None,
                                })

                        if len(batch) >= 20:
                            inserted = insert_pings_batch(batch, db_path)
                            logger.debug("Committed %d AIS pings to %s", inserted, db_path.name)
                            batch.clear()

                    elif msg_type == "ShipStaticData":
                        stat_data = msg.get("Message", {}).get("ShipStaticData", {})
                        if stat_data:
                            mmsi = str(meta.get("MMSI") or stat_data.get("UserID", ""))
                            if mmsi:
                                imo_num = stat_data.get("ImoNumber")
                                imo_str = str(imo_num) if imo_num and str(imo_num) != "0" else None
                                callsign = str(stat_data.get("CallSign", "")).strip() or None
                                name = str(stat_data.get("Name", "")).strip() or str(meta.get("ShipName", "")).strip() or None
                                vtype = stat_data.get("Type")
                                draught = stat_data.get("MaximumStaticDraught")
                                draught_val = float(draught) if draught is not None and draught > 0 else None
                                dest = str(stat_data.get("Destination", "")).strip() or None
                                dim = stat_data.get("Dimension") or {}
                                length = (dim.get("A", 0) or 0) + (dim.get("B", 0) or 0)
                                width = (dim.get("C", 0) or 0) + (dim.get("D", 0) or 0)
                                ts = normalize_timestamp(meta.get("time_utc"))

                                static_batch.append({
                                    "mmsi": mmsi,
                                    "imo": imo_str,
                                    "callsign": callsign,
                                    "ship_name": name,
                                    "vessel_type": int(vtype) if vtype is not None else None,
                                    "draught": draught_val,
                                    "dimension_length": float(length) if length > 0 else None,
                                    "dimension_width": float(width) if width > 0 else None,
                                    "destination": dest,
                                    "last_updated": ts,
                                })

                        if len(static_batch) >= 10:
                            inserted = insert_static_batch(static_batch, db_path)
                            logger.debug("Committed %d static records to %s", inserted, db_path.name)
                            static_batch.clear()

        except asyncio.CancelledError:
            if batch:
                insert_pings_batch(batch, db_path)
            if static_batch:
                insert_static_batch(static_batch, db_path)
            logger.info("AIS daemon shutdown gracefully.")
            break
        except Exception as e:
            logger.warning("AISstream connection dropped (%s). Reconnecting in %ds...", e, backoff)
            if batch:
                insert_pings_batch(batch, db_path)
                batch.clear()
            if static_batch:
                insert_static_batch(static_batch, db_path)
                static_batch.clear()
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="OilTrace Persistent Live AIS Streamer")
    parser.add_argument("--duration", type=int, default=None, help="Run duration in seconds (default runs indefinitely)")
    args = parser.parse_args()

    try:
        asyncio.run(run_ais_daemon(duration_seconds=args.duration))
    except KeyboardInterrupt:
        logger.info("Stopped by user.")
