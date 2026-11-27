"""Keep draft slide images in S3, leaving only their object keys in the stored draft.

The browser sends and receives images as data URLs. Object keys are created here and
are never accepted from a request.
"""
import base64
import binascii
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256

from .b_aws_clients import BUCKET, s3
from .b_powerpoint import Draft

# Data URL prefix -> (content type, extension, leading bytes of a valid file)
TYPES = {
    "data:image/png;base64": ("image/png", "png", b"\x89PNG\r\n\x1a\n"),
    "data:image/jpeg;base64": ("image/jpeg", "jpg", b"\xff\xd8\xff"),
}
POOL = ThreadPoolExecutor(max_workers=8)


def decode(data_url):
    prefix, _, encoded = data_url.partition(",")
    if prefix not in TYPES:
        raise ValueError("Slide images must be PNG or JPEG.")
    content_type, extension, signature = TYPES[prefix]
    try:
        data = base64.b64decode(encoded, validate=True)
    except binascii.Error as exc:
        raise ValueError("A slide image could not be opened.") from exc
    if not data.startswith(signature):
        raise ValueError("A slide image could not be opened.")
    return data, content_type, extension


def store_images(draft: Draft, draft_id: str, saved: set) -> Draft:
    """Return a copy of the draft that holds S3 keys. Keys in `saved` are already uploaded."""
    stored = draft.model_copy(deep=True)
    uploads = {}
    # Check every image before uploading any of them.
    for slide in stored.slides:
        if not slide.image:
            continue
        data, content_type, extension = decode(slide.image)
        slide.image = f"drafts/{draft_id}/{sha256(data).hexdigest()}.{extension}"
        if slide.image not in saved:
            uploads[slide.image] = (data, content_type)

    def put(entry):
        key, (data, content_type) = entry
        s3.put_object(Bucket=BUCKET, Key=key, Body=data, ContentType=content_type)

    list(POOL.map(put, uploads.items()))
    return stored


def image_keys(draft: Draft) -> set:
    return {slide.image for slide in draft.slides if slide.image.startswith("drafts/")}


def load_images(draft: Draft) -> Draft:
    """Return a copy of a stored draft with its S3 keys turned back into data URLs.

    Drafts saved before images moved to S3 already hold data URLs and pass through unchanged.
    """
    def fetch(key):
        response = s3.get_object(Bucket=BUCKET, Key=key)
        with response["Body"] as body:
            encoded = base64.b64encode(body.read()).decode("ascii")
        content_type = "image/png" if key.endswith(".png") else "image/jpeg"
        return f"data:{content_type};base64,{encoded}"

    keys = list(image_keys(draft))
    urls = dict(zip(keys, POOL.map(fetch, keys)))
    loaded = draft.model_copy(deep=True)
    for slide in loaded.slides:
        slide.image = urls.get(slide.image, slide.image)
    return loaded
