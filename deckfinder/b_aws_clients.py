"""Shared AWS session and S3 client."""

import os

import boto3
from botocore.config import Config

REGION = os.environ["AWS_REGION"]
BUCKET = os.environ["DECK_BUCKET"]
SESSION = boto3.Session(region_name=REGION)
# The regional endpoint works for new buckets at once; the global one can redirect for hours.
s3 = SESSION.client("s3", endpoint_url=f"https://s3.{REGION}.amazonaws.com",
                    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))
