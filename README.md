# NBA tracker, run on open models

Plain code updates scores, records, ranks, odds and player averages. An open model writes only the daily recap and the weekly opinion-log entry.

## Set up (about 10 minutes)
1. **Model key.** At openrouter.ai, add $5 of credit and create an API key. Set the key's **credit limit to $1 a month**; that is your hard ceiling.
2. **GitHub repo.** Create a repo (for example `nba-tracker`) and put these files in it, including the `.github` folder.
3. **Store the key.** Repo > Settings > Secrets and variables > Actions > New repository secret. Name: `OPENROUTER_API_KEY`. Never put the key in a file or a chat.
4. **Dry run.** Actions > "NBA tracker daily update" > Run workflow, leaving "Dry run" ticked. Read the recap on the run page.
5. **Real run.** Run it again with "Dry run" unticked. After that it runs every morning.

The recap arrives as a comment on an issue called "Daily recap", which GitHub emails you or sends to its phone app.

## Where the page lives
https://88clo.github.io/nba-tracker/ (GitHub Pages, publishing from the `main` branch, root folder). Every time the daily run saves `index.html`, GitHub republishes the site.

## Change models
Edit the two lines at the top of `writer.py`, or set `RECAP_MODELS` / `WEEKLY_MODELS` in the workflow. The first model is used; the rest are fallbacks.

To run on your own computer instead: `LLM_BASE_URL=http://localhost:11434/v1 LLM_API_KEY=ollama RECAP_MODELS=<model> WEEKLY_MODELS=<model> python update.py`

## Safety checks
- Any team's record differs from the official standings: the run fails and the page is left alone. GitHub emails you.
- The model uses a number, score or tracked player it was not given: the draft is sent back. If it keeps failing, the recap is written by code and the opinion entry waits until the next day.
- Spending stops at $0.02 per recap and $0.15 per opinion entry.
- A second model, starting fresh, checks every claim in the opinion entry against the data; problems go back to the writer.
- Neither check is perfect. Skim the opinion log.

## Use the agent for something else
`agent.py` is independent of basketball. Call `agent.run(models, system, task, tools, answer_schema, check)`. Write `check` first: if you can't say in code what a bad answer looks like, the job isn't ready for a cheap model.

## Test
`python tests/test_offline.py` replays past games with a fake model. No key or network needed. (It is written for the page as of Dec 28, 2026.)
