# RouterAPI Daily Model Authenticity Verification

Public automated authenticity audit archive for [RouterAPI](https://routerapi.net), powered by **GitHub Actions** and unmodified open-source [`canarybyte/veridrop`](https://github.com/canarybyte/veridrop).

- **Schedule**: Daily at `09:00 UTC+8` (`01:00 UTC`) via [GitHub Actions](./actions)
- **Live Verification Page**: https://routerapi.net/verify
- **Monitored Flagship Models**:
  - `gpt-6.2-sol` (OpenAI protocol · `standard` 7-detector suite)
  - `gemini-4-neon` (Gemini OpenAI-compat protocol · `standard` 7-detector suite)
- **Historical Archive**: All earlier third-party [HvoyaI (`hvoyai.com`)](https://www.hvoyai.com/domains/routerapi.net/) verification records (`2026-12-11` – `2026-12-16`) are preserved intact in [`hvoyai-reports.json`](./hvoyai-reports.json).

> Because HvoyaI discontinued public automated API keys, RouterAPI transitioned daily scheduled checks on `2026-12-20` to public GitHub Actions runners executing unmodified open-source Veridrop. Every run publishes an immutable GitHub Actions log link and sanitized raw JSON report under [`reports/`](./reports/).
