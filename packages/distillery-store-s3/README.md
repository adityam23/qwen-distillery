# distillery-store-s3

S3-compatible artifact store (Cloudflare R2, RustFS, …). Part of [qwen-distillery](../../README.md).

## Config

```yaml
store:
  kind: s3
  bucket: distillery
  endpoint_url: https://s3.example.com   # omit for AWS S3
  region: us-east-1                      # optional
  prefix: ""                             # optional; prepended to every key
  profile: null                          # optional AWS profile
  proxy_url: null                        # optional; an HTTP proxy for store requests only
  multipart_threshold_mb: 64             # optional; larger objects upload in parts
```

Credentials are never part of the config. They come from the standard AWS sources: the `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` environment variables, or the named `profile`.

The plugin only uses the S3 API, so any S3-compatible server works if it supports conditional writes. Requests use path-style addressing.

## Conformance

A store may hold run state only if it passes the conditional-write conformance suite (ADR-0026). `make test-integration` runs the suite against a throwaway RustFS container. To run it against another server, set `DISTILLERY_S3_TEST_ENDPOINT`, `DISTILLERY_S3_TEST_BUCKET` and the AWS credentials for that bucket. The suite writes under a random prefix in the bucket.
