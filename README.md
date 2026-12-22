# Council for Hermes Agent

Ask two to four models a question. They answer independently, challenge one another, and revise their positions before a moderator weighs the evidence. You can follow the exchange, pause between rounds, and see where the models still disagree.

[Read a real debate](examples/library.md) · [Download the offline replay](https://github.com/John-MiracleWorker/hermes-council/releases/download/v0.5.1/library.html) · [Setup guide](council/references/setup.md) · [MIT license](LICENSE)

![Council debate room: Cedar challenges Pine on whether a library survey would miss people who cannot visit during open hours.](docs/room.png)

## Install

You need [Hermes Agent](https://hermes-agent.nousresearch.com/docs/), Python 3.9+ on macOS or Linux (including WSL), and access to at least two models. They can share a provider. You can also run entirely on local endpoints.

```sh
hermes skills install John-MiracleWorker/hermes-council/council
```

Review the installer prompt. Open a new Hermes chat in the same profile, then send these separately:

```text
/council setup
/council doctor
```

Setup asks for your models and moderator. Doctor checks the local configuration without calling the panel. Never paste API keys into chat. For a first **live** trial, try:

```text
/council Use seats s1 and s2, one round, brief, maximum 3 calls. Should we cache search results for five minutes or invalidate them on writes?
```

That requests two independent answers and one synthesis. Your providers may charge for those calls. The default is question-only: Council does not include your chat history unless you request a reviewed context run.

<details>
<summary>Alternative: install from the release ZIP</summary>

Download the [installer ZIP](https://github.com/John-MiracleWorker/hermes-council/releases/download/v0.5.1/hermes-council-0.5.1.zip), unzip it, and open a terminal in the folder containing `install.py`. Inspect the files, then run:

```sh
python3 install.py --check
python3 install.py
```

Follow the wizard or decline it and use `/council setup` later. The installer refuses to overwrite an existing Council skill. Use one installation method, not both.

</details>

## See what changes after a challenge

In the [sample debate](examples/library.md), two local models both start by recommending more library books. Then one points out that a survey might miss the people locked out by short opening hours. One model changes its recommendation. The other changes the experiment it would run. The moderator also misattributes a proposed test, which is why the original replies are worth keeping.

[Full transcript screenshot](docs/transcript.png) · [Narrow-screen view](docs/phone.png) · [Replay source](examples/library.html)

## Which provider do I choose?

- **I already use models in Hermes:** Enter the provider ID you use with Hermes, then the exact model ID. Run the helper with your Hermes installation's Python. This mode needs a compatible Hermes Agent auxiliary-client adapter. You can reuse existing logins; Council doesn't install auth plugins.
- **I use Ollama, llama.cpp, LM Studio or a compatible API:** Enter `compatible` as the provider. Enter the exact model ID and the API base URL, not the chat completions path. For example, Ollama commonly uses `http://localhost:11434/v1`. Run `ollama list` to see your installed model names. If the endpoint needs a bearer token, supply the **name** of a dedicated `COUNCIL_*_KEY` environment variable, not its value. Python's standard library suffices for text-only compatible mode.

See the [configuration guide](council/references/setup.md) and [placeholder config](council/templates/panel.example.json) for aliases, per-seat image support, context budgets and non-interactive setup.

## Try it

| Prompt | What happens |
| --- | --- |
| `/council What could break this migration plan?` | Independent openings, cross-examination, replies, adaptive follow-ups and synthesis. Supply the plan or explicitly request reviewed context. |
| `/council Go deep on this design. Allow up to 8 extra exchanges.` | Extends the debate only while there's a productive follow-up. |
| `/council Pause between rounds so I can challenge the assumptions.` | Lets you intervene before continuing. |
| `/council Review the attached report using this thread.` | Starts the optional reviewed-evidence workflow. |
| `/council Replay the previous debate.` | Opens the saved room without making new model calls, if the run is still available. |

Hermes Desktop can open a live, read-only debate room. The room shows public replies when they finish, not hidden reasoning or token-level output. On a remote terminal or chat platform without preview, use the text transcript or export a standalone HTML replay. Don't expose the loopback watcher publicly.

## ZIP installation details

- The installer copies only files in `manifest.json` into `skills/council` under the selected Hermes home. It does not change your chat model, existing skills, provider config, or global memory. It refuses to replace an existing Council. `python3 install.py --check` verifies the package manifest without installing. A manifest checks file consistency, not publisher identity.
- By default the destination is `$HERMES_HOME` or `~/.hermes`. For a named profile, specify its actual directory, for example `python3 install.py --home "$HOME/.hermes/profiles/my-profile"`. Use the same profile in Hermes. A terminal outside Hermes may not inherit your active profile.
- To install without prompts, use `python3 install.py --non-interactive`. Configure in chat or run `python3 "$HOME/.hermes/skills/council/scripts/panel.py" setup` for the default home. The panel lives outside the skill, in `council.json`. It is never included in this package.
- To update, stop active runs, move the old skill folder **outside** the skills tree, then reinstall. Keep the old folder until tested. To uninstall, remove only the installed `skills/council` folder. If desired, remove its `council.json` separately. Scratch runs, reviews and exported replays are separate local data. Do not delete a shared scratch directory.

## Privacy and cost

**The portable edition starts with the question only.** Every participant may receive other participants' public answers. A local URL can relay to a remote service. Use only endpoints you trust. Never include secrets or sensitive records. Optional [Continuity evidence](council/references/continuity.md) uses a read-only same-thread index, reviewed selections, per-seat limits and bounded lookups. It is not a production action agent. The scanner cannot certify content as safe. Use context only with a compatible Hermes history schema and permission to share the particular sources. Pillow and pypdf are optional for image and PDF conversion. The installer downloads nothing.

Two, three and four seats have default adaptive caps of 21, 24 and 27 helper dispatches. These are not dollar caps. The moderator is an editor, not an independent fact checker; inspect evidence before acting on recommendations.

## For maintainers

Run `python3 -B -m unittest discover -s tests -v` from the unpacked directory. Tests use temporary homes and local fixtures, not real provider credentials. Optional image tests skip when Pillow is unavailable. `python3 build.py` refreshes the allowlisted manifest and creates a ZIP outside the source tree. The project is [MIT licensed](LICENSE). See [NOTICE](NOTICE.md) for provenance. The self-contained `council/` subdirectory follows the [Hermes skills format](https://hermes-agent.nousresearch.com/docs/user-guide/features/skills). Install the whole directory, not just `SKILL.md`.
