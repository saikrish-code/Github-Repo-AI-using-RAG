# Development

The [README](../README.md#run-it-locally) covers setup.

- Tables are created when the API starts. There are no migrations, so a changed model needs a new database or a manual change.
- SQLite data lives in `backend/reposage.db`, whichever folder you start the API from.
- If Redis is not reachable the first time a repository is added, indexing runs in the API process.
- Without an LLM key, chat returns the matching code sections instead of a written answer.

## Checks

```bash
cd backend && python -m pytest tests
cd frontend && npx tsc --noEmit && npm run build
```

## Evaluation

From `backend`, `python eval/generate_dataset.py` builds the question set and `python eval/run.py` scores it. Results are written to `backend/eval/results`.
