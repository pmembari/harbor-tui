# Architecture

The Textual interface uses an asynchronous HTTPX Harbor API client. Authentication is resolved locally; the pull resolver chooses a compatible executable based on artifact metadata. Generic OCI artifacts use ORAS. Classification is preliminary and manifest-level verification is planned. Registry operations are read-only; downloads and folder creation modify local storage.
