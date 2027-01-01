# Client examples

Two small clients that use only what ships with the language: Python's
standard library and JavaScript's built-in `fetch`. No packages to
install, and no real keys anywhere in the code.

Start the gateway first (mock mode needs no provider keys), then run
either example from the repo root:

```powershell
python examples/python_client.py
node examples/javascript_client.mjs
```

Each one creates a demo project with a monthly budget (the API key is
shown once), sends a simple prompt through `/v1/chat`, a harder one
through the OpenAI-shaped `/v1/chat/completions`, streams a reply, and
shows what a bad key error looks like.

To reuse a project instead of creating one each run, set
`ROUTEWISE_API_KEY`. `ROUTEWISE_BASE_URL` points the examples at a
gateway somewhere else, and `ROUTEWISE_ADMIN_TOKEN` is sent when
creating the project if the gateway has `ADMIN_TOKEN` set.
