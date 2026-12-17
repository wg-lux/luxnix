# Documentation Docker Compose example

Preserved from `docs/docker-compose.yml` for reference; this is not runnable as
is. Before using it for a local preview, verify the mount path, root MkDocs
configuration, and required plugins. The image and volume mapping are unchanged.

```yaml
services:
  docs:
    image: squidfunk/mkdocs-material:9.5.31
    volumes:
      - ./:docs
    ports:
      - 8000:8000
```
