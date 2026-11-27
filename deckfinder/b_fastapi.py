import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4
from zipfile import BadZipFile

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from lxml.etree import XMLSyntaxError
from pptx.exc import PackageNotFoundError

from .b_aws_clients import BUCKET, s3
from .b_cognito import member, router as account_router, teacher
from .b_powerpoint import MAX_DECK_BYTES, Draft, open_deck, render_pptx, slide_view
from .b_s3_draft_images import image_keys, load_images, store_images
from .b_solr_search import get_model, search, solr_request
from .d_dynamodb import fetch_decks, get_record, list_owned_records, list_ready_decks, table

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app):
    get_model()
    yield


app = FastAPI(title="DeckFinder", lifespan=lifespan)
app.include_router(account_router)
WEB = Path(__file__).resolve().parent.parent / "web"


def public_fields(item):
    return {field: item[field] for field in ("id", "title", "course", "status", "created_at")}


def now():
    return datetime.now(timezone.utc).isoformat()


@app.get("/api/library")
def library(user=Depends(teacher)):
    return [public_fields(item) for item in list_owned_records(user["id"])]


def owned_draft(draft_id, user):
    item = get_record(draft_id)
    if not item or item["owner"] != user["id"] or item["status"] != "draft":
        raise HTTPException(404, "Draft unavailable.")
    return item


def stored_draft(item):
    return Draft.model_validate_json(item["draft"])


def save_draft(draft, owner, draft_id, created_at, saved_images=frozenset()):
    try:
        stored = store_images(draft, draft_id, saved_images)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    data = stored.model_dump_json()
    if len(data.encode("utf-8")) > 340_000:
        raise HTTPException(413, "Draft too large. Shorten the slide text.")
    table.put_item(Item={
        "id": draft_id, "owner": owner, "status": "draft", "title": draft.title,
        "course": draft.course, "created_at": created_at, "draft": data,
    })
    return {"id": draft_id}


@app.post("/api/drafts", status_code=201)
def create_draft(draft: Draft, user=Depends(teacher)):
    return save_draft(draft, user["id"], uuid4().hex, now())


@app.get("/api/drafts/{draft_id}")
def load_draft(draft_id: str, user=Depends(teacher)):
    return load_images(stored_draft(owned_draft(draft_id, user)))


@app.put("/api/drafts/{draft_id}")
def update_draft(draft_id: str, draft: Draft, user=Depends(teacher)):
    prior = owned_draft(draft_id, user)
    return save_draft(draft, user["id"], draft_id, prior["created_at"],
                      image_keys(stored_draft(prior)))


def publish(data, title, course, owner):
    deck_id = uuid4().hex
    item = {"id": deck_id, "owner": owner, "status": "processing", "title": title,
            "course": course, "created_at": now(), "key": f"published/{deck_id}.pptx"}
    table.put_item(Item=item)
    try:
        s3.put_object(Bucket=BUCKET, Key=item["key"], Body=data,
                      ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation")
    except Exception:
        # An object may still have arrived if the response was lost. The worker can recover it.
        table.update_item(
            Key={"id": deck_id}, UpdateExpression="SET #state = :failed",
            ConditionExpression="#state = :processing",
            ExpressionAttributeNames={"#state": "status"},
            ExpressionAttributeValues={":failed": "failed", ":processing": "processing"},
        )
        raise
    return public_fields(item)


@app.post("/api/upload", status_code=202)
def upload(file: UploadFile = File(), title: str = Form(min_length=1, max_length=160),
           course: str = Form(default="", max_length=100), user=Depends(teacher)):
    if not (file.filename or "").lower().endswith(".pptx"):
        raise HTTPException(422, "Choose a .pptx file.")
    data = file.file.read(MAX_DECK_BYTES + 1)
    if len(data) > MAX_DECK_BYTES:
        raise HTTPException(413, "Decks can be up to 25 MB.")
    try:
        open_deck(data)
    except (BadZipFile, PackageNotFoundError, XMLSyntaxError, ValueError, KeyError) as exc:
        raise HTTPException(422, "The PowerPoint could not be opened.") from exc
    return publish(data, title, course, user["id"])


@app.post("/api/drafts/{draft_id}/publish", status_code=202)
def publish_draft(draft_id: str, user=Depends(teacher)):
    draft = load_images(stored_draft(owned_draft(draft_id, user)))
    try:
        data = render_pptx(draft)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return publish(data, draft.title, draft.course, user["id"])


@app.get("/api/search")
def find_decks(q: str = Query(min_length=1, max_length=300),
               mode: str = Query(default="hybrid", pattern="^(hybrid|keyword|vector)$"),
               user=Depends(member)):
    matches = search(q.strip(), mode) if q.strip() else []
    records = fetch_decks(matches)
    ranked = []
    for match in matches:
        item = records.get(match["deck_id"])
        if item and item["status"] == "ready":
            ranked.append({**public_fields(item), "slide": match["slide_number"],
                           "slide_title": match.get("slide_title", ""),
                           "excerpt": match["content"][:420]})
    return ranked[:10]


@app.delete("/api/decks/{deck_id}")
def delete_deck(deck_id: str, user=Depends(teacher)):
    """Delete one of the teacher's own drafts or decks."""
    item = get_record(deck_id)
    if not item or item["owner"] != user["id"]:
        raise HTTPException(404, "Deck unavailable.")
    if item["status"] == "processing":
        # The worker could still be adding this deck to the search index.
        raise HTTPException(409, "This deck is still processing. Try again shortly.")
    # The record goes last, so a delete that fails partway can be retried.
    if item["status"] == "draft":
        keys = image_keys(stored_draft(item))
    else:
        solr_request("POST", "update", params={"commit": "true"},
                     json={"delete": {"query": f'deck_id:"{item["id"]}"'}})
        keys = {item["key"]}
    for key in keys:
        s3.delete_object(Bucket=BUCKET, Key=key)
    table.delete_item(Key={"id": item["id"]})
    return {"id": item["id"]}


@app.get("/api/decks")
def all_decks(user=Depends(member)):
    """Every deck that is ready, newest first, so students can browse."""
    return [public_fields(item) for item in list_ready_decks()]


def ready_deck(deck_id):
    item = get_record(deck_id)
    if not item or item["status"] != "ready":
        raise HTTPException(404, "Deck unavailable.")
    return item


@app.get("/api/decks/{deck_id}/slides")
def deck_slides(deck_id: str, user=Depends(member)):
    """The deck's slides, so it can be read in the browser without downloading it."""
    item = ready_deck(deck_id)
    response = s3.get_object(Bucket=BUCKET, Key=item["key"])
    with response["Body"] as body:
        data = body.read(MAX_DECK_BYTES + 1)
    try:
        slides = slide_view(data)
    except (BadZipFile, PackageNotFoundError, XMLSyntaxError, ValueError, KeyError) as exc:
        raise HTTPException(422, "This deck could not be opened for viewing. Download it instead.") from exc
    return {**public_fields(item), "slides": slides}


@app.get("/api/decks/{deck_id}/download")
def download(deck_id: str, user=Depends(member)):
    item = get_record(deck_id)
    if not item or item["status"] != "ready":
        raise HTTPException(404, "Deck unavailable.")
    disposition = "attachment; filename*=UTF-8''" + quote(item["title"] + ".pptx", safe="")
    return {"url": s3.generate_presigned_url("get_object", Params={
        "Bucket": BUCKET, "Key": item["key"], "ResponseContentDisposition": disposition,
    }, ExpiresIn=180)}


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/index.html", methods=["GET", "HEAD"], include_in_schema=False)
def frontend_page():
    return FileResponse(WEB / "f_page.html", media_type="text/html")


@app.api_route("/app.js", methods=["GET", "HEAD"], include_in_schema=False)
def frontend_script():
    return FileResponse(WEB / "f_actions.js", media_type="text/javascript")


@app.api_route("/styles.css", methods=["GET", "HEAD"], include_in_schema=False)
def frontend_styles():
    return FileResponse(WEB / "f_styles.css", media_type="text/css")
