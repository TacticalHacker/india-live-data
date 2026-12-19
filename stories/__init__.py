"""Data stories: short, readable analyses built from the files the pipeline publishes.

Each story is a small package under ``stories/``. It reads a published feed file
(Parquet or CSV, local or from the public S3 bucket), works out a few numbers with
DuckDB, and writes a page that explains them in plain language. See stories/README.md.
"""
