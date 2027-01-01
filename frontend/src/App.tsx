import { useCallback, useEffect, useState } from "react";
import {
  api,
  forgetAdminToken,
  storedAdminToken,
  type ApiKeyInfo,
  type ChatResponse,
  type DailyUsage,
  type DashboardSummary,
  type EvalRun,
  type RequestPage,
} from "./api";

const money = (value: number) => `$${value.toFixed(6)}`;

export default function App() {
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [requests, setRequests] = useState<RequestPage | null>(null);
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [error, setError] = useState("");
  const [apiKey, setApiKey] = useState(() => localStorage.getItem("routewise_key") ?? "");
  const [prompt, setPrompt] = useState("Say hello in one line.");
  const [tier, setTier] = useState<"auto" | "cheap" | "strong">("auto");
  const [chatResult, setChatResult] = useState<ChatResponse | null>(null);
  const [evalRuns, setEvalRuns] = useState<EvalRun[]>([]);
  const [keyProjectId, setKeyProjectId] = useState<number | null>(
    () => Number(localStorage.getItem("routewise_project_id")) || null,
  );
  const [projectKeys, setProjectKeys] = useState<ApiKeyInfo[]>([]);
  const [newKey, setNewKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [daily, setDaily] = useState<DailyUsage[]>([]);
  const [hasAdminToken, setHasAdminToken] = useState(() => Boolean(storedAdminToken()));

  useEffect(() => {
    const sync = () => setHasAdminToken(Boolean(storedAdminToken()));
    window.addEventListener("routewise-admin-token", sync);
    return () => window.removeEventListener("routewise-admin-token", sync);
  }, []);

  const refresh = useCallback(async () => {
    try {
      const [summaryData, requestData, evalData, dailyData] = await Promise.all([
        api.summary(),
        api.requests({ q: search, status, page, pageSize: 10 }),
        api.evals(),
        api.daily(14),
      ]);
      setSummary(summaryData);
      setRequests(requestData);
      setEvalRuns(evalData.runs);
      setDaily(dailyData.days);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reach the RouteWise API.");
    }
  }, [search, status, page]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const loadKeys = useCallback(async (projectId: number) => {
    try {
      setProjectKeys(await api.keys(projectId));
    } catch {
      setProjectKeys([]);
    }
  }, []);

  useEffect(() => {
    if (keyProjectId) void loadKeys(keyProjectId);
  }, [keyProjectId, loadKeys, summary?.total_requests]);

  async function createDemoProject() {
    setBusy(true);
    try {
      const project = await api.createProject("demo", 1.0);
      setApiKey(project.api_key);
      localStorage.setItem("routewise_key", project.api_key);
      setKeyProjectId(project.id);
      localStorage.setItem("routewise_project_id", String(project.id));
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create a project.");
    } finally {
      setBusy(false);
    }
  }

  async function sendChat() {
    if (!apiKey) {
      setError("Create a demo project first to get an API key.");
      return;
    }
    setBusy(true);
    try {
      setChatResult(await api.chat(apiKey, prompt, tier));
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Chat request failed.");
    } finally {
      setBusy(false);
    }
  }

  async function revokeKey(keyId: number) {
    if (!keyProjectId) return;
    setBusy(true);
    try {
      await api.revokeKey(keyProjectId, keyId);
      await loadKeys(keyProjectId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not revoke that key.");
    } finally {
      setBusy(false);
    }
  }

  async function rotateKey(key: ApiKeyInfo) {
    if (!keyProjectId) return;
    setBusy(true);
    try {
      const rotated = await api.rotateKey(keyProjectId, key.id);
      setNewKey(rotated.api_key);
      // If the rotated key was the one this browser uses, swap it in.
      if (apiKey && key.masked_key.startsWith(apiKey.slice(0, 11))) {
        setApiKey(rotated.api_key);
        localStorage.setItem("routewise_key", rotated.api_key);
      }
      await loadKeys(keyProjectId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not rotate that key.");
    } finally {
      setBusy(false);
    }
  }

  async function runEvaluation() {
    setBusy(true);
    try {
      const result = await api.runEvals();
      setEvalRuns((previous) => [...result.runs, ...previous]);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Evaluation failed to start.");
    } finally {
      setBusy(false);
    }
  }

  const maxModelRequests = Math.max(1, ...(summary?.model_mix.map((m) => m.requests) ?? [1]));
  const latestRouted = evalRuns.find((run) => run.mode === "routed" && run.status === "completed");
  const latestPremium = evalRuns.find((run) => run.mode === "premium_only" && run.status === "completed");
  const evalSavingPct =
    latestRouted && latestPremium && latestPremium.estimated_cost_usd > 0
      ? (100 * (latestPremium.estimated_cost_usd - latestRouted.estimated_cost_usd)) /
        latestPremium.estimated_cost_usd
      : null;

  return (
    <main>
      <header>
        <h1>RouteWise</h1>
        <p>Simple requests to cheap models. Hard requests to strong models. Every decision logged.</p>
        {summary?.mock_mode && <span className="badge">Mock providers</span>}{" "}
        {hasAdminToken && (
          <button className="badge-button" onClick={() => { forgetAdminToken(); void refresh(); }}>
            Forget admin token
          </button>
        )}
      </header>

      {error && <div className="error">{error}</div>}

      <section className="cards">
        <div className="card"><span>Requests</span><strong>{summary?.total_requests ?? 0}</strong></div>
        <div className="card"><span>Estimated cost</span><strong>{money(summary?.estimated_cost_usd ?? 0)}</strong></div>
        <div className="card"><span>Saved vs premium-only</span><strong>{money(summary?.estimated_cost_saved_usd ?? 0)}</strong></div>
        <div className="card"><span>Cache hits</span><strong>{summary?.cache_hits ?? 0}</strong></div>
        <div className="card"><span>Latency p50 / p95</span><strong>{summary?.latency_p50_ms ?? 0} / {summary?.latency_p95_ms ?? 0} ms</strong></div>
      </section>

      <section className="panel" style={{ marginBottom: 14 }}>
        <h2>Daily usage</h2>
        <p className="muted">
          Requests per day for the last 14 days (UTC). Light is cheap tier,
          green is strong tier, red is errors. Hover a bar for the day's
          estimated cost and cache hits.
        </p>
        <div className="daily-chart">
          {daily.map((day) => {
            const max = Math.max(1, ...daily.map((d) => d.requests));
            const pct = (value: number) => `${(value / max) * 100}%`;
            return (
              <div className="daily-col" key={day.date}
                   title={`${day.date}: ${day.requests} requests, ${money(day.estimated_cost_usd)} estimated, ${day.cache_hits} cache hits, ${day.errors} errors`}>
                <span className="daily-count">{day.requests || ""}</span>
                <div className="daily-bar">
                  {day.errors > 0 && (
                    <div className="daily-errors" style={{ height: pct(day.errors) }} />
                  )}
                  {day.strong_requests > 0 && (
                    <div className="daily-strong" style={{ height: pct(day.strong_requests) }} />
                  )}
                  {day.cheap_requests > 0 && (
                    <div className="daily-cheap" style={{ height: pct(day.cheap_requests) }} />
                  )}
                </div>
                <span className="daily-label">{day.date.slice(5)}</span>
              </div>
            );
          })}
        </div>
        {daily.length > 0 && daily.every((day) => day.requests === 0) && (
          <p className="muted">No requests in the last 14 days yet.</p>
        )}
      </section>

      <section className="grid">
        <div className="panel">
          <h2>Try it</h2>
          {!apiKey && (
            <button onClick={createDemoProject} disabled={busy}>Create demo project</button>
          )}
          {apiKey && <p className="muted">Demo project key saved in this browser.</p>}
          <textarea value={prompt} onChange={(e) => setPrompt(e.target.value)} rows={4} />
          <select value={tier} onChange={(e) => setTier(e.target.value as typeof tier)}
                  aria-label="Model tier">
            <option value="auto">Auto tier</option>
            <option value="cheap">Cheap tier</option>
            <option value="strong">Strong tier</option>
          </select>
          <button onClick={sendChat} disabled={busy || !prompt.trim()}>Send through RouteWise</button>
          {chatResult && (
            <div className="result">
              <p>{chatResult.answer}</p>
              <p className="muted">
                {chatResult.provider} · {chatResult.model} · {chatResult.tier} tier ·{" "}
                {chatResult.cache_hit ? "cache hit · free" : money(chatResult.estimated_cost_usd)} ·{" "}
                {chatResult.latency_ms} ms
              </p>
              <p className="muted">{chatResult.routing_reason}</p>
            </div>
          )}
        </div>

        <div className="panel">
          <h2>Model mix</h2>
          {(summary?.model_mix ?? []).map((mix) => (
            <div className="bar-row" key={mix.model}>
              <span>{mix.model} <em>{mix.tier}</em></span>
              <div className="bar"><div style={{ width: `${(mix.requests / maxModelRequests) * 100}%` }} /></div>
              <span>{mix.requests}</span>
            </div>
          ))}
          {summary?.model_mix.length === 0 && <p className="muted">No requests yet. Send one from Try it.</p>}
          <h2>Budget usage</h2>
          {(summary?.spend_by_project ?? []).map((project) => (
            <div className="bar-row" key={project.id}>
              <span>{project.name}</span>
              <div className="bar budget"><div style={{ width: `${Math.min(100, project.budget_used_pct)}%` }} /></div>
              <span>{money(project.spent_usd)} / {money(project.budget_usd)}</span>
            </div>
          ))}
        </div>
      </section>

      <section className="panel" style={{ marginBottom: 14 }}>
        <h2>Evaluations</h2>
        <p className="muted">
          50 fixed prompts, routed versus premium-only. Quality is the share of
          answers containing every expected keyword.
          {summary?.mock_mode &&
            " Mock answers prove the harness and cost accounting, not model quality."}
        </p>
        <button onClick={runEvaluation} disabled={busy}>Run evaluation</button>
        {latestRouted && latestPremium ? (
          <>
            <div className="cards" style={{ margin: "18px 0 6px" }}>
              <div className="card">
                <span>Routed quality</span>
                <strong>
                  {Math.round((latestRouted.quality_score ?? 0) * 100)}% ·{" "}
                  {latestRouted.passed_count}/{latestRouted.prompt_count}
                </strong>
              </div>
              <div className="card">
                <span>Premium-only quality</span>
                <strong>
                  {Math.round((latestPremium.quality_score ?? 0) * 100)}% ·{" "}
                  {latestPremium.passed_count}/{latestPremium.prompt_count}
                </strong>
              </div>
              <div className="card">
                <span>Routed est. cost</span>
                <strong>{money(latestRouted.estimated_cost_usd)}</strong>
              </div>
              <div className="card">
                <span>Premium-only est. cost</span>
                <strong>{money(latestPremium.estimated_cost_usd)}</strong>
              </div>
              <div className="card">
                <span>Estimated saving</span>
                <strong>{evalSavingPct !== null ? `${evalSavingPct.toFixed(1)}%` : "—"}</strong>
              </div>
            </div>
            <table>
              <thead>
                <tr>
                  <th>Category</th><th>Routed passed</th><th>Premium passed</th>
                  <th>Routed est. cost</th><th>Premium est. cost</th>
                </tr>
              </thead>
              <tbody>
                {latestRouted.categories.map((category) => {
                  const premiumCategory = latestPremium.categories.find(
                    (item) => item.category === category.category,
                  );
                  return (
                    <tr key={category.category}>
                      <td>{category.category}</td>
                      <td>{category.passed}/{category.total}</td>
                      <td>{premiumCategory ? `${premiumCategory.passed}/${premiumCategory.total}` : "—"}</td>
                      <td>{money(category.estimated_cost_usd)}</td>
                      <td>{premiumCategory ? money(premiumCategory.estimated_cost_usd) : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </>
        ) : (
          <p className="muted">No completed evaluation yet. Run one to compare quality and cost.</p>
        )}
      </section>

      <section className="panel" style={{ marginBottom: 14 }}>
        <h2>API keys</h2>
        <p className="muted">
          Keys are shown masked. Rotating issues a replacement and stops the
          old key immediately; the new key is shown once.
        </p>
        <select
          value={keyProjectId ?? ""}
          aria-label="Project for API keys"
          onChange={(e) => {
            const id = Number(e.target.value) || null;
            setKeyProjectId(id);
            setNewKey("");
            if (id) localStorage.setItem("routewise_project_id", String(id));
          }}
        >
          <option value="">Choose a project</option>
          {(summary?.spend_by_project ?? []).map((project) => (
            <option key={project.id} value={project.id}>{project.name}</option>
          ))}
        </select>
        {newKey && (
          <div className="result">
            <p className="muted">New key, shown once. Copy it now:</p>
            <p><code>{newKey}</code></p>
          </div>
        )}
        {keyProjectId && (
          <table>
            <thead>
              <tr><th>Key</th><th>Status</th><th>Created</th><th></th></tr>
            </thead>
            <tbody>
              {projectKeys.map((key) => (
                <tr key={key.id}>
                  <td><code>{key.masked_key}</code></td>
                  <td>{key.revoked ? "Revoked" : "Active"}</td>
                  <td>{key.created_at ? new Date(key.created_at).toLocaleString() : "—"}</td>
                  <td>
                    {!key.revoked && (
                      <>
                        <button disabled={busy} onClick={() => rotateKey(key)}>Rotate</button>{" "}
                        <button disabled={busy} onClick={() => revokeKey(key.id)}>Revoke</button>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {keyProjectId && projectKeys.length === 0 && (
          <p className="muted">No keys on this project yet.</p>
        )}
      </section>

      <section className="panel">
        <h2>Requests</h2>
        <div className="filters">
          <input placeholder="Search prompts" value={search}
                 onChange={(e) => { setSearch(e.target.value); setPage(1); }} />
          <select value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
            <option value="">All statuses</option>
            <option value="success">Success</option>
            <option value="cache_hit">Cache hit</option>
            <option value="error">Error</option>
          </select>
        </div>
        <p>
          <button onClick={() => {
            api.downloadCsv({ q: search, status }).catch((err) =>
              setError(err instanceof Error ? err.message : "CSV export failed."));
          }}>
            Download CSV
          </button>
          <span className="muted"> Exports the current search and status filter.</span>
        </p>
        <table>
          <thead>
            <tr><th>Prompt</th><th>Model</th><th>Status</th><th>Tokens</th><th>Est. cost</th><th>Latency</th><th>Why this model</th></tr>
          </thead>
          <tbody>
            {(requests?.items ?? []).map((item) => (
              <tr key={item.id}>
                <td>{item.prompt_preview}</td>
                <td>{item.model ?? "—"}</td>
                <td>{item.status}</td>
                <td>{item.input_tokens} → {item.output_tokens}</td>
                <td>{money(item.estimated_cost_usd)}</td>
                <td>{item.latency_ms} ms</td>
                <td className="muted">{item.routing_reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="pager">
          <button disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
          <span>Page {requests?.page ?? 1} of {requests?.pages ?? 0} · {requests?.total ?? 0} requests</span>
          <button disabled={!requests || page >= requests.pages} onClick={() => setPage(page + 1)}>Next</button>
        </div>
      </section>

      <footer>Costs are estimates from stored list prices, not billing data.</footer>
    </main>
  );
}
