# Always-On Harness

A single-user terminal agent that keeps working after its client disconnects. Send a message, close the terminal, and read the reply from the outbox later. The worker uses OpenRouter or the Claude Agent SDK for conversation and SQLite for everything that needs to survive a restart.

[Watch the walkthrough on YouTube](https://youtu.be/TzoCDLfpZ1I) · [View the local MP4](demo/walkthrough.mp4)

## Run locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) on Linux or macOS. Clone the repository and start the worker.

```sh
git clone https://github.com/ArshanBhanage/Always-On-Harness.git
cd Always-On-Harness
uv sync --locked
```

For OpenRouter, enter your API key in the worker terminal and start the worker. The key stays out of shell history. The worker uses `openai/gpt-4.1-nano` by default and bills requests through OpenRouter. Set `HARNESS_MODEL` to an OpenRouter model ID to choose one explicitly.

```sh
export OPENROUTER_API_KEY="$(uv run python -c 'from getpass import getpass; print(getpass("OpenRouter API key: "))')"
uv run python harness.py run
```

For a direct Anthropic connection, set `ANTHROPIC_API_KEY` alone. The worker selects OpenRouter whenever `OPENROUTER_API_KEY` is present and nonempty. For the offline walkthrough, simply run `uv run python harness.py run`.

From another terminal in the same checkout, try a message.

```sh
uv run python harness.py send 'Why does bread dough rise?'
uv run python harness.py outbox
```

## Try the full loop without an API key

With the worker running and a fresh database, run these commands from the second terminal. Wait for each request to appear in `pending` before approving it. On an existing database, use the IDs printed by `pending`.

```sh
uv run python harness.py send '/remember The library closes at six.'
uv run python harness.py pending
uv run python harness.py approve 1
uv run python harness.py send '/recall'
uv run python harness.py send '/remind 10 Return the library book'
uv run python harness.py pending
uv run python harness.py approve 2
```

Ten seconds after the second approval, the outbox will contain the following reminder. Each line includes its outbox ID and the inbox event that produced it.

```text
[6] inbox 4 | Reminder: Return the library book
```

Use `outbox --after 5` to read entries newer than ID 5. To refuse a proposed change, use `deny ID`. A decision applies once, to the exact text and delay shown in `pending`.

## Worker behavior

The inbox accepts messages while the worker is offline. Each pass moves due timers into the inbox and selects the oldest eligible event. A timer delivers its stored text directly to the outbox. An overdue reminder fires on the first available pass after restart.

For a free-form message, the worker sends the selected model the latest 32 approved notes and six prior outbox entries paired with their inputs. The model can answer, propose a note, or propose a reminder. Built-in tools are disabled. Only the owner's CLI can approve a proposal. Approval saves the note or starts the countdown in the same transaction that records the decision.

The database lives at `state/harness.db`. Set `HARNESS_STATE` to the same absolute directory for all clients and the worker to use another location. A file lock allows one worker per directory. Replies and completion markers commit together. A crash during a model call can repeat that call. Failed calls retry after five and ten seconds, then leave a failure message in the outbox.

## Run on a Linux server

Clone into `~/Always-On-Harness` and run `uv sync --locked` there. For OpenRouter requests, place `OPENROUTER_API_KEY=your-key` in `~/.config/always-on-harness.env` with file mode 600. Install the included systemd user service from the checkout.

```sh
mkdir -p ~/.config/systemd/user
cp deploy/always-on-harness.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now always-on-harness
loginctl enable-linger "$USER"
journalctl --user -u always-on-harness -f
```

Lingering keeps the user service running after logout and starts it at boot. The server administrator may need to enable it. Submit messages and inspect the outbox over SSH using the same account.

## Tests

```sh
uv run --locked python -m unittest -v
```

The tests use temporary databases and a substitute SDK response to exercise approval, denial, restart recovery, reminder delivery, and retries.

Project reference: [NeuralAgent](https://github.com/avbiswas/neural-agent).
