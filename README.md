# DeckFinder

An AWS-hosted lecture library. Teachers can upload an existing PowerPoint or create one in the browser. Students can search published decks by meaning or by exact terms and download the full presentation.

DeckFinder adapts MemoryLane's search pipeline. Apache Solr runs BM25 and vector nearest-neighbor searches in parallel, BGE generates the embeddings, and FastAPI fuses the rankings and returns one result per deck with a matching slide excerpt.

- **Amazon Cognito** handles sign-in and the teacher and student roles.
- **Amazon S3** stores PowerPoint files and draft slide images, and delivers downloads through expiring links.
- **Amazon SQS** queues background indexing separately from the search API.
- **Amazon DynamoDB** stores metadata, draft content, and processing status.
- **Amazon EC2** hosts the app, indexing worker, and private Apache Solr service.

See [AWS deployment and demo instructions](deploy/README.md) for setup and benchmarking. Users create student or teacher accounts on the website; teacher accounts need the `TEACHER_SIGNUP_CODE` set in `.env`. The editor supports two layouts, text, PNG/JPEG images, and slide reordering. Teachers can delete their own drafts and decks, except while a deck is processing. Published decks can be searched and downloaded by accounts in the `teachers` or `students` group of the Cognito user pool. Indexing covers text embedded in slides and tables. Decks without searchable slide text are indexed using their title and course.
