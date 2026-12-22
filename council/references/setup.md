# Configure a panel

Use `/council setup` in a new Hermes chat or `python3 -B scripts/panel.py setup` from the installed skill directory. No model calls are made during setup. Use exact provider and model IDs from your own installation or endpoint. There are no bundled accounts, universal model names or automatic substitutions.

## Choices

- **Hermes native:** Enter the exact Hermes provider ID and model. Existing Hermes logins and installed provider plugins handle credentials. Do not put credentials in Council configuration. Provider `auto` is not permitted. Native mode uses internal Hermes Agent auxiliary-client APIs, which can vary by release. Run the helper with your Hermes Agent interpreter (commonly `~/.hermes/hermes-agent/venv/bin/python`). If your checkout is elsewhere, set `COUNCIL_HERMES_ROOT` to its directory. Preserve the profile's `HERMES_HOME` independently of the checkout. If this adapter is unavailable use an explicitly selected compatible endpoint instead.
- **OpenAI-compatible:** Enter `compatible`, the exact model ID, and the API base URL. The client appends `/chat/completions`. Works with Python's standard library. `http://localhost:11434/v1` is a common Ollama base; confirm your actual listener and use `ollama list` for available models. Other servers can use HTTPS. Plain HTTP is accepted only on loopback. No redirects, embedded credentials, URL parameters, cloud fallback or environment HTTP proxy. For a key-protected endpoint set `key_env` to a dedicated variable **name** such as `COUNCIL_NORTH_KEY` and provide the secret to the process outside chat. No key is needed for an unauthenticated local server. Use only a trusted endpoint. Direct mode requires nonstreaming Chat Completions, `max_tokens`, a model ID in the response, and a normal text `stop` result. Responses-only endpoints need a native provider adapter.
- All seats may be native, compatible or a mix. You do not need a particular vendor or local GPU. Use distinct models where possible. A locally hosted relay does not guarantee offline inference. Do not enter secret values in chat, shell examples, labels, URLs, or model IDs.

## Settings

`council.json` lives in the current Hermes home (`HERMES_HOME`, otherwise `~/.hermes`), outside the skill directory. Seats are `s1` through `s4`, in list order. A short label of up to eight characters is shown in the room. The full model ID appears in the transcript. Choose a moderator slot; default `s1`. Opening arguments remain independent even for the moderator. The moderator also performs follow-up checks and final synthesis.

Use `templates/panel.example.json` as a starting point, replacing every placeholder. Supply `--from-file PATH` to `panel.py setup` for non-interactive installation. The wizard and importer refuse to overwrite an existing configuration. To change an existing panel, edit its JSON locally, then run `panel.py doctor`. Only change panels between runs: a changed configuration blocks resume. Roll back the settings to resume an older run.

Optional per-seat keys:

| Key | Default | Meaning |
| --- | --- | --- |
| `vision` | `false` | Accept reviewed pictures in addition to descriptions. Enable only for a compatible model and adapter. |
| `evidence_bytes` | `16000` | UTF-8 evidence budget, 8000 to 32000. Separate from debate history and images. |
| `aliases` | `[]` | Exact additional response model IDs. Use only after verifying the endpoint's alias mapping. Never use wildcards. |
| `stream` | `false` except `google-ai-ultra` | Native adapters only. Aggregates a complete reply before publication. |
| `base_url` | required for `compatible` | API root, not a complete request URL. |
| `key_env` | unset | Compatible connections only. Name must be `COUNCIL_` plus a name and `_KEY`. |

## Troubleshooting

- `panel.py paths` locates config, scratch and the standard Hermes interpreter path. `panel.py doctor` checks structure, local requirements and presence of named key variables. It does not contact providers or prove that credentials, quotas, model names or vision work.
- If `/council` is missing, open a new session or use `/reload-skills`. Check the active profile and that terminal tools can see the same files. Containers need the skill, the correct home and a reachable endpoint inside their environment. Native Windows is not supported; install under WSL instead.
- `unexpected model` means the reply reported a different ID. Check the server; do not silently accept a change. `blocked` means the panel did not finish. Inspect the status and resume only when appropriate. `status` and `export` do not call providers.
- The default adaptive maximum is 21, 24 or 27 helper dispatches for two, three or four seats respectively. That includes retry space. A first low-cost trial with two seats and `--brief --rounds 1 --max-calls 3` has two openings and one synthesis, with no retry headroom. A cap does not limit all provider-internal requests or guarantee a bill.
