"""Shared AWS session and S3 client."""

import os

import boto3
from botocore.config import Config

REGION = os.environ["AWS_REGION"]
BUCKET = os.environ["DECK_BUCKET"]
SESSION = boto3.Session(region_name=REGION)
s3 = SESSION.client("s3", config=Config(signature_version="s3v4"))
