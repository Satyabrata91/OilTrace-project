#!/usr/bin/env python3
"""
scripts/ingest_live_ais_to_db.py — SIH26143 OilTrace

High-performance streaming batch ingester for raw AISstream JSONL captures
into the canonical SQLite database (data/live_ais.db).

Capabilities:
1. Parses both PositionReport and ShipStaticData messages.
2. Normalizes timestamps to strictly formatted ISO 8601 UTC (YYYY-MM-DDTHH:MM:SSZ)
   eliminating the ASCII space comparison defect in SQLite BETWEEN queries.
3. Populates:
   - `ais_pings`: Kinematic position reports with spatial coordinates and SOG/COG.
   - `vessel_static`: Vessel registry with IMO, CallSign, Type, Draught, Dimensions.
4. Uses WAL mode, 5,000-row batch transactions, and establishes composite B-tree indexes
   for sub-millisecond spatio-temporal queries.
"""

from __future__ import annotations

import glob
import json
import logging
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("ingest_live_ais")

_PROJ_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = _PROJ_ROOT / "data" / "live_ais.db"
RAW_CAPTURE_DIR = _PROJ_ROOT / "data" / "raw" / "aisstream_capture"


def normalize_aisstream_timestamp(raw_ts: Optional[str], fallback_dt: Optional[datetime] = None) -> str:
    """
    Normalizes diverse timestamp strings to canonical ISO 8601 UTC:
    'YYYY-MM-DDTHH:MM:SSZ' or 'YYYY-MM-DDTHH:MM:SS.ffffffZ'.
    Handles:
      - '2026-09-09 06:02:16.311438702 +0000 UTC'
      - '2026-09-09T06:02:16.080533+00:00'
      - '2026-09-09T06:02:16Z'
    """
    if not raw_ts:
        dt = fallback_dt or datetime.now(timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    raw_ts = raw_ts.strip()

    # AISstream Go string format: '2026-09-09 06:02:16.311438702 +0000 UTC'
    if " +0000 UTC" in raw_ts or " UTC" in raw_ts:
        clean = raw_ts.replace(" +0000 UTC", "").replace(" UTC", "").strip()
        parts = clean.split(" ")
        if len(parts) == 2:
            date_part, time_part = parts
            # Limit fractional seconds to 6 digits (microseconds) for Python fromisoformat
            if "." in time_part:
                t_sec, t_frac = time_part.split(".", 1)
                t_frac = t_frac[:6].ljust(6, "0")
                iso_str = f"{date_part}T{t_sec}.{t_frac}+00:00"
            else:
                iso_str = f"{date_part}T{time_part}+00:00"
            try:
                dt = datetime.fromisoformat(iso_str).astimezone(timezone.utc)
                return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                pass

    # Standard ISO string with T
    try:
        dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00")).astimezone(timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        pass

    # Last resort: if string begins with YYYY-MM-DD HH:MM:SS
    if len(raw_ts) >= 19 and raw_ts[4] == "-" and raw_ts[7] == "-" and raw_ts[10] == " ":
        return raw_ts[:10] + "T" + raw_ts[11:19] + "Z"

    dt = fallback_dt or datetime.now(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def init_db(db_path: Path) -> sqlite3.Connection:
    """Initializes tables and high-performance composite indexes."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path), timeout=30.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL;")
    con.execute("PRAGMA busy_timeout=15000;")
    con.execute("PRAGMA synchronous=NORMAL;")
    con.execute("PRAGMA cache_size=-64000;")  # 64MB cache

    # Dynamic pings table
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

    # Vessel registry static metadata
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

    # Essential composite indexes for forensic queries
    con.execute("CREATE INDEX IF NOT EXISTS idx_ais_time_space ON ais_pings(timestamp, lat, lon);")
    con.execute("CREATE INDEX IF NOT EXISTS idx_ais_mmsi_time ON ais_pings(mmsi, timestamp);")
    con.execute("CREATE INDEX IF NOT EXISTS idx_ais_space_time ON ais_pings(lat, lon, timestamp);")
    con.commit()
    return con


def ingest_file(file_path: Path, con: sqlite3.Connection) -> Tuple[int, int]:
    """Ingests a single JSONL capture file in chunks."""
    logger.info("Ingesting raw capture file: %s (%0.1f MB)", file_path.name, file_path.stat().st_size / (1024 * 1024))
    
    pings_batch: List[Tuple] = []
    static_batch: Dict[str, Tuple] = {}
    
    pings_inserted = 0
    static_upserted = 0
    
    cur = con.cursor()

    def flush_pings():
        nonlocal pings_inserted
        if not pings_batch:
            return
        cur.executemany("""
            INSERT OR IGNORE INTO ais_pings 
            (mmsi, timestamp, lat, lon, sog, cog, heading, ship_name, vessel_type)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """, pings_batch)
        pings_inserted += cur.rowcount
        pings_batch.clear()

    def flush_static():
        nonlocal static_upserted
        if not static_batch:
            return
        cur.executemany("""
            INSERT INTO vessel_static
            (mmsi, imo, callsign, ship_name, vessel_type, draught, dimension_length, dimension_width, destination, last_updated)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
        """, list(static_batch.values()))
        static_upserted += len(static_batch)
        static_batch.clear()

    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        for line_num, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except Exception:
                continue

            raw = record.get("raw") or record
            msg_type = raw.get("MessageType") or record.get("message_type")
            meta = raw.get("MetaData") or {}
            msg = raw.get("Message") or {}

            # Parse captured timestamp fallback
            cap_str = record.get("captured_at")
            fallback_dt = None
            if cap_str:
                try:
                    fallback_dt = datetime.fromisoformat(cap_str.replace("Z", "+00:00"))
                except Exception:
                    pass

            # Timestamp normalization
            raw_ts = meta.get("time_utc") or record.get("timestamp")
            canon_ts = normalize_aisstream_timestamp(raw_ts, fallback_dt)

            mmsi = str(meta.get("MMSI") or record.get("mmsi") or "")
            ship_name = str(meta.get("ShipName") or record.get("ship_name") or "").strip()

            if msg_type == "PositionReport":
                pos_data = msg.get("PositionReport") or {}
                mmsi_pos = str(pos_data.get("UserID") or mmsi)
                if not mmsi_pos or mmsi_pos == "0":
                    continue

                lat = pos_data.get("Latitude")
                if lat is None:
                    lat = meta.get("latitude")
                lon = pos_data.get("Longitude")
                if lon is None:
                    lon = meta.get("longitude")

                if lat is None or lon is None:
                    continue

                lat = float(lat)
                lon = float(lon)

                # Filter invalid coordinates
                if lat < -90.0 or lat > 90.0 or lon < -180.0 or lon > 180.0 or (lat == 0.0 and lon == 0.0):
                    continue

                sog = float(pos_data.get("Sog", 0.0) or 0.0)
                cog = float(pos_data.get("Cog", 0.0) or 0.0)
                heading = float(pos_data.get("TrueHeading", 511.0) or 511.0)

                pings_batch.append((
                    mmsi_pos,
                    canon_ts,
                    round(lat, 6),
                    round(lon, 6),
                    round(sog, 2),
                    round(cog, 2),
                    round(heading, 1),
                    ship_name or None,
                    None,
                ))

                if len(pings_batch) >= 2500:
                    flush_pings()
                    con.commit()

            elif msg_type == "ShipStaticData":
                stat_data = msg.get("ShipStaticData") or {}
                mmsi_stat = str(stat_data.get("UserID") or mmsi)
                if not mmsi_stat or mmsi_stat == "0":
                    continue

                imo_num = stat_data.get("ImoNumber")
                imo_str = str(imo_num) if imo_num and str(imo_num) != "0" else None
                callsign = str(stat_data.get("CallSign", "")).strip() or None
                name = str(stat_data.get("Name", "")).strip() or ship_name or None
                vtype = stat_data.get("Type")
                draught = stat_data.get("MaximumStaticDraught")
                draught_val = float(draught) if draught is not None and draught > 0 else None
                dest = str(stat_data.get("Destination", "")).strip() or None

                dim = stat_data.get("Dimension") or {}
                length = (dim.get("A", 0) or 0) + (dim.get("B", 0) or 0)
                width = (dim.get("C", 0) or 0) + (dim.get("D", 0) or 0)

                static_batch[mmsi_stat] = (
                    mmsi_stat,
                    imo_str,
                    callsign,
                    name,
                    int(vtype) if vtype is not None else None,
                    draught_val,
                    float(length) if length > 0 else None,
                    float(width) if width > 0 else None,
                    dest,
                    canon_ts,
                )

                if len(static_batch) >= 1000:
                    flush_static()
                    con.commit()

    flush_pings()
    flush_static()
    con.commit()

    return pings_inserted, static_upserted


def main():
    logger.info("Starting batch live AIS ingestion into %s", DB_PATH)
    if not RAW_CAPTURE_DIR.exists():
        logger.error("Raw capture directory %s does not exist.", RAW_CAPTURE_DIR)
        return 1

    files = sorted(RAW_CAPTURE_DIR.glob("*.jsonl"))
    if not files:
        logger.warning("No .jsonl files found in %s", RAW_CAPTURE_DIR)
        return 0

    con = init_db(DB_PATH)
    total_pings = 0
    total_static = 0

    try:
        for f in files:
            p_cnt, s_cnt = ingest_file(f, con)
            logger.info("Completed %s: +%d pings, +%d static vessel records", f.name, p_cnt, s_cnt)
            total_pings += p_cnt
            total_static += s_cnt

        cur = con.cursor()
        cur.execute("SELECT COUNT(*) FROM ais_pings;")
        final_pings = cur.fetchone()[0]
        cur.execute("SELECT COUNT(DISTINCT mmsi) FROM ais_pings;")
        unique_mmsi = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM vessel_static;")
        static_count = cur.fetchone()[0]

        logger.info(
            "=== Ingestion Complete ===\n"
            "Total ais_pings: %d\n"
            "Unique Vessels (MMSI): %d\n"
            "Static Vessel Profiles: %d",
            final_pings, unique_mmsi, static_count
        )
    finally:
        con.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
