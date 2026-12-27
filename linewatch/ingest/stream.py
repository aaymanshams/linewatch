"""Station events through Redpanda: a producer for the stations and a consumer into Postgres."""

import argparse
import json
from collections.abc import Iterable
from typing import Any

from confluent_kafka import Consumer, KafkaError, Producer
from confluent_kafka.admin import AdminClient, NewTopic

from linewatch import config, db
from linewatch.generator.units import Event
from linewatch.ingest.events import store_batch, to_message

BATCH = 10_000
# localhost resolves to IPv6 first on some machines, where Docker does not listen.
BROKER: dict[str, Any] = {"bootstrap.servers": config.KAFKA, "broker.address.family": "v4"}


def group(database: str) -> str:
    return f"writer-{database}"


def reset_topic(database: str) -> None:
    """Start from an empty topic, so a new seed never mixes with an old one."""
    admin = AdminClient(BROKER)
    name = config.topic(database)
    if name in admin.list_topics(timeout=10).topics:
        for future in admin.delete_topics([name], operation_timeout=30).values():
            future.result()
    for future in admin.delete_consumer_groups([group(database)]).values():
        try:
            future.result()
        except Exception as error:  # the group does not exist on the first run
            if error.args[0].code() not in (
                KafkaError.GROUP_ID_NOT_FOUND,
                KafkaError.NOT_COORDINATOR,
            ):
                raise
    for future in admin.create_topics([NewTopic(name, num_partitions=3)]).values():
        future.result()


class Publisher:
    def __init__(self, database: str) -> None:
        self.topic = config.topic(database)
        self.producer = Producer({**BROKER, "linger.ms": 50, "compression.type": "lz4"})
        self.sent = 0

    def publish(self, events: Iterable[Event]) -> None:
        for event in events:
            value = json.dumps(to_message(event)).encode()
            while True:
                try:
                    # Same station, same partition: a station's events stay in arrival order.
                    self.producer.produce(self.topic, value, key=event.station_id)
                    break
                except BufferError:  # local queue full: let it drain, then try again
                    self.producer.poll(0.5)
            self.sent += 1
        self.producer.poll(0)

    def close(self) -> None:
        left = self.producer.flush(60)
        if left:
            raise RuntimeError(f"{left} events were not delivered")


def consume(database: str, follow: bool) -> int:
    """Read events and store them. Without follow, stop at the end of every partition."""
    consumer = Consumer(
        {
            **BROKER,
            "group.id": group(database),
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
            "enable.partition.eof": True,
        }
    )
    consumer.subscribe([config.topic(database)])
    finished: set[int] = set()
    stored = 0
    partitions = 3
    try:
        with db.connect(database) as conn:
            while follow or len(finished) < partitions:
                batch = []
                messages = consumer.consume(BATCH, timeout=1.0)
                for message in messages:
                    error = message.error()
                    if error is None:
                        batch.append(json.loads(message.value() or b""))
                        finished.discard(message.partition())
                    elif error.code() == KafkaError._PARTITION_EOF:
                        finished.add(message.partition() or 0)
                    else:
                        raise RuntimeError(error)
                if batch:
                    stored += store_batch(conn, batch)
                    # Commit the offset only after the database commit. A crash in between
                    # means the batch is read twice, which store_batch allows.
                    consumer.commit(asynchronous=False)
    finally:
        consumer.close()
    return stored


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Consume station events into Postgres")
    parser.add_argument("--database", default=config.DATABASE)
    parser.add_argument("--follow", action="store_true", help="keep running and wait for events")
    args = parser.parse_args()
    print(f"stored {consume(args.database, args.follow)} new events")
