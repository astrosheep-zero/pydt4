"""Create an isolated DEVONthink database and benchmark pydt4 property reads."""

import argparse
import json
import statistics
import time
from datetime import datetime
from pathlib import Path

from pydt4 import DEVONthink, Database


def timed(call):
    started = time.perf_counter()
    value = call()
    return time.perf_counter() - started, value


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--records", type=int, default=1000)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--database-path", type=Path)
    args = parser.parse_args()
    if args.records < 1 or args.rounds < 1:
        parser.error("--records and --rounds must be positive")

    app = DEVONthink(timeout=120)
    database_path = args.database_path
    if database_path is None:
        name = "pydt4-dogfood-" + datetime.now().strftime("%Y%m%d-%H%M%S")
        database_path = Path.cwd() / "build" / "dogfood-databases" / f"{name}.dtBase2"
    database_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    if args.database_path is None:
        database = app.create_database(str(database_path))
    else:
        database = app.open_database(str(database_path))
    if not isinstance(database, Database):
        raise TypeError(f"database command returned {type(database).__name__}, not Database")
    name = database.name
    initial_count = len(database.records)
    if initial_count > args.records:
        raise ValueError(f"database already has {initial_count} records, more than requested {args.records}")
    print(f"Opened database: {name} ({database.uuid}), {initial_count} existing records", flush=True)
    print(f"Database path: {database_path}", flush=True)

    for index in range(initial_count, args.records):
        database.create_record_with({
            "name": f"Dogfood {index:04d}",
            "type": "markdown",
            "plain_text": f"# Dogfood {index:04d}\n\nCreated by pydt4.\n",
        })
        created = index - initial_count + 1
        if created % 100 == 0 or index + 1 == args.records:
            print(f"Created {created}/{args.records - initial_count} records", flush=True)
    creation_seconds = time.perf_counter() - started
    actual_count = len(database.records)
    if actual_count != args.records:
        raise AssertionError(f"expected {args.records} records, got {actual_count}")

    def individual():
        return [record.name for record in database.records]

    def batch():
        return database.records["name"]

    # Warm up both paths and verify that they return identical values.
    _, expected = timed(batch)
    _, actual = timed(individual)
    if actual != expected:
        raise AssertionError("individual and batch reads returned different names")

    individual_seconds = []
    batch_seconds = []
    for round_index in range(args.rounds):
        calls = (("individual", individual), ("batch", batch))
        if round_index % 2:
            calls = tuple(reversed(calls))
        for label, call in calls:
            elapsed, names = timed(call)
            if names != expected:
                raise AssertionError(f"{label} returned inconsistent names")
            (individual_seconds if label == "individual" else batch_seconds).append(elapsed)
            print(f"round {round_index + 1} {label}: {elapsed:.6f}s", flush=True)

    individual_median = statistics.median(individual_seconds)
    batch_median = statistics.median(batch_seconds)
    result = {
        "database": name,
        "database_uuid": database.uuid,
        "database_path": str(database_path),
        "records": actual_count,
        "initial_records": initial_count,
        "added_records": actual_count - initial_count,
        "creation_seconds": creation_seconds,
        "individual_seconds": individual_seconds,
        "batch_seconds": batch_seconds,
        "individual_median": individual_median,
        "batch_median": batch_median,
        "speedup": individual_median / batch_median,
    }
    print("RESULT " + json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
