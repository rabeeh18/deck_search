# DeckFinder

An AWS-hosted lecture library. Teachers can upload an existing PowerPoint or create one in the browser. Students can search published decks by meaning or by exact terms and download the full presentation.

DeckFinder adapts MemoryLane's search pipeline. Apache Solr runs BM25 and vector nearest-neighbor searches in parallel, BGE generates the embeddings, and FastAPI fuses the rankings and returns one result per deck with a matching slide excerpt.

- **Amazon Cognito** stores accounts, signs users in and issues the tokens that carry the teacher and student roles.
- **Amazon S3** stores PowerPoint files and draft slide images, and delivers downloads through expiring links.
- **Amazon SQS** queues background indexing separately from the search API.
- **Amazon DynamoDB** stores metadata, draft content, and processing status.
- **Amazon EC2** hosts the app, indexing worker, and private Apache Solr service.

## Where to start in the code

`f_` means frontend, `b_` means backend, and `d_` means database.

| File | What it does |
| --- | --- |
| [`web/f_page.html`](web/f_page.html) | The page, including sign-up, search, upload, and the slide editor. |
| [`web/f_actions.js`](web/f_actions.js) | Handles clicks and forms, keeps the user signed in, shows the slide viewer, and calls the API. |
| [`web/f_styles.css`](web/f_styles.css) | Controls how the page looks. |
| [`deckfinder/b_fastapi.py`](deckfinder/b_fastapi.py) | Receives browser requests to upload, edit, publish, search, download, or delete decks. |
| [`deckfinder/b_cognito.py`](deckfinder/b_cognito.py) | Creates accounts, signs users in through Cognito, renews and checks sign-in tokens, and checks teacher and student permissions. |
| [`deckfinder/b_aws_clients.py`](deckfinder/b_aws_clients.py) | Sets up the shared AWS connection and S3 client. |
| [`deckfinder/b_powerpoint.py`](deckfinder/b_powerpoint.py) | Builds `.pptx` files from drafts and extracts text from slides. |
| [`deckfinder/b_s3_draft_images.py`](deckfinder/b_s3_draft_images.py) | Saves draft images to S3 and loads them when a draft is opened. |
| [`deckfinder/b_indexing_worker.py`](deckfinder/b_indexing_worker.py) | Picks up SQS jobs, reads PowerPoints from S3, indexes them in Solr, and marks them ready. |
| [`deckfinder/b_solr_search.py`](deckfinder/b_solr_search.py) | Runs keyword and semantic searches, ranks results, and defines the Solr index fields. |
| [`deckfinder/d_dynamodb.py`](deckfinder/d_dynamodb.py) | Connects to the deck table and looks up drafts and published decks. |

- **Upload and index:** The browser sends the file to FastAPI. FastAPI creates the DynamoDB record and saves the file to S3. S3 sends an SQS message, and the worker picks it up to make the slides searchable in Solr.
- **Search and download:** FastAPI asks Solr for matches and DynamoDB for deck details. When a student downloads a result, FastAPI gives the browser a temporary link and the browser gets the file directly from S3.

[`deploy/aws.yaml`](deploy/aws.yaml) defines the AWS resources. [`compose.yaml`](compose.yaml) starts Caddy, FastAPI, the worker, and Solr on EC2.

See [AWS deployment and demo instructions](deploy/README.md) for setup and benchmarking. Users create an account on the website and choose student or teacher. The website sends sign-in details to FastAPI, which checks them with Cognito; the browser keeps the sign-in for up to 30 days. Students can browse all decks, search them, read them slide by slide in the browser, and download them. The editor supports two layouts, text, PNG/JPEG images, and slide reordering. Teachers can delete their own drafts and decks, except while a deck is processing. Published decks can be searched and downloaded by accounts in the `teachers` or `students` group of the Cognito user pool. Indexing covers text embedded in slides and tables. Decks without searchable slide text are indexed using their title and course.
