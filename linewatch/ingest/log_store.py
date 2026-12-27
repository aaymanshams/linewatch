"""Station log files: raw text in object storage, one searchable document per line in OpenSearch."""

import logging
from collections.abc import Iterator
from typing import Any

import boto3
from botocore.exceptions import ClientError
from opensearchpy import OpenSearch, helpers

from linewatch import config
from linewatch.privacy import mask_text

MAPPING = {
    "settings": {"number_of_shards": 1, "number_of_replicas": 0, "refresh_interval": "-1"},
    "mappings": {
        "properties": {
            "at": {"type": "date"},
            "factory_id": {"type": "keyword"},
            "line_id": {"type": "keyword"},
            "station_id": {"type": "keyword"},
            "level": {"type": "keyword"},
            "component": {"type": "keyword"},
            "message": {"type": "text"},
            "file": {"type": "keyword"},
        }
    },
}


def search_client() -> OpenSearch:
    logging.getLogger("opensearch").setLevel(logging.ERROR)
    return OpenSearch(config.OPENSEARCH_URL, timeout=30)


def s3_client() -> Any:
    return boto3.client(
        "s3",
        endpoint_url=config.S3_URL,
        aws_access_key_id=config.S3_USER,
        aws_secret_access_key=config.S3_PASSWORD,
        region_name="us-east-1",
    )


def parse(station_id: str, key: str, text: str) -> Iterator[dict[str, Any]]:
    """One document per log line. Employee numbers are masked before anything is indexed."""
    line_id = station_id.split(":")[0]
    for line in text.splitlines():
        at, level, component, message = line.split(maxsplit=3)
        yield {
            "at": at,
            "factory_id": line_id.split("-")[0],
            "line_id": line_id,
            "station_id": station_id,
            "level": level,
            "component": component,
            "message": mask_text(message),
            "file": key,
        }


class LogStore:
    def __init__(self, database: str) -> None:
        self.bucket, self.index = config.bucket(database), config.log_index(database)
        self.s3, self.search = s3_client(), search_client()

    def reset(self) -> None:
        try:
            self.s3.create_bucket(Bucket=self.bucket)
        except ClientError as error:
            if error.response["Error"]["Code"] != "BucketAlreadyOwnedByYou":
                raise
        self.search.indices.delete(index=self.index, ignore_unavailable=True)
        self.search.indices.create(index=self.index, body=MAPPING)

    def add_day(self, files: dict[str, str]) -> None:
        """Save a day's files. Keys look like 2026-11-20/CHN-L1/rf_test.log."""
        documents = []
        for key, text in files.items():
            self.s3.put_object(Bucket=self.bucket, Key=key, Body=text.encode())
            _, line_id, name = key.split("/")
            station_id = f"{line_id}:{name.removesuffix('.log')}"
            documents += [
                {"_index": self.index, "_source": d} for d in parse(station_id, key, text)
            ]
        helpers.bulk(self.search, documents, chunk_size=2000)

    def finish(self) -> int:
        self.search.indices.refresh(index=self.index)
        return int(self.search.count(index=self.index)["count"])
