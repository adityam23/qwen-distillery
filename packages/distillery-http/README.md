# distillery-http

The HTTP client that plugins of [qwen-distillery](../../README.md) use to reach their services, such as the Runpod API, MLflow and ntfy. It is a library for plugins, not a plugin itself.

`connect` builds the client. On a node that joined the tailnet, its requests go through the node's proxy (ADR-0030). `Service` sends requests and raises the plugin's own error for an error reply, an unexpected reply or a request that got no reply, so no `httpx` error escapes a plugin. `distillery.http.testing` holds the base of the plugins' in-process stand-ins for their services.
