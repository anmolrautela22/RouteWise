import { useCallback, useEffect, useState } from "react";
import {
  api,
  forgetAdminToken,
  storedAdminToken,
  type ApiKeyInfo,
  type ChatResponse,
  type DailyUsage,
  type DashboardSummary,
  type EvalHistoryRun,
  type EvalRun,
  type ModelInfo,
  type RequestDetail,
  type RequestPage,
  type RoutingSettings,
  type WebhookDelivery,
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
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [priceDrafts, setPriceDrafts] = useState<Record<number, { input: string; output: string }>>({});
  const [detail, setDetail] = useState<RequestDetail | null>(null);
  const [evalHistory, setEvalHistory] = useState<EvalHistoryRun[]>([]);
  const [routing, setRouting] = useState<RoutingSettings | null>(null);
  const [strongKeywords, setStrongKeywords] = useState("");
  const [cheapKeywords, setCheapKeywords] = useState("");
  const [purgeDays, setPurgeDays] = useState("90");
  const [confirmPurge, setConfirmPurge] = useState(false);
  const [notice, setNotice] = useState("");
  const [deliveries, setDeliveries] = useState<WebhookDelivery[]>([]);
  const [demoRateLimit, setDemoRateLimit] = useState("");

  useEffect(() => {
    const sync = () => setHasAdminToken(Boolean(storedAdminToken()));
    window.addEventListener("routewise-admin-token", sync);
    return () => window.removeEventListener("routewise-admin-token", sync);
  }, []);

  const refresh = useCallback(async () => {
    try {
      const [summaryData, requestData, evalData, dailyData, modelData,
             historyData, routingData, deliveryData] = await Promise.all([
        api.summary(),
        api.requests({ q: search, status, page, pageSize: 10 }),
        api.evals(),
        api.daily(14),
        api.models(),
        api.evalHistory(20),
        api.routingSettings(),
        api.webhookDeliveries(1, 10),
      ]);
      setSummary(summaryData);
      setRequests(requestData);
      setEvalRuns(evalData.runs);
      setDaily(dailyData.days);
      setModels(modelData.models);
      setEvalHistory(historyData.runs);
      setDeliveries(deliveryData.items);
      // Load the routing editor once; refreshes must not wipe edits
      // that have not been saved yet.
      setRouting((previous) => {
        if (previous) return previous;
        setStrongKeywords(routingData.strong_keywords.join(", "));
        setCheapKeywords(routingData.cheap_keywords.join(", "));
        return routingData;
      });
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
    const trimmed = demoRateLimit.trim();
    const rateLimit = trimmed === "" ? null : Number(trimmed);
    if (rateLimit !== null &&
        (!Number.isInteger(rateLimit) || rateLimit < 0)) {
      setError("Rate limit must be a whole number of requests per minute, " +
               "0 for unlimited, or blank for the global default.");
      return;
    }
    setBusy(true);
    try {
      const project = await api.createProject("demo", 1.0, rateLimit);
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

  async function savePrices(model: ModelInfo) {
    const draft = priceDrafts[model.id];
    if (!draft) return;
    const input = Number(draft.input);
    const output = Number(draft.output);
    if (!Number.isFinite(input) || !Number.isFinite(output) || input < 0 || output < 0) {
      setError("Prices must be numbers of zero or more, in dollars per 1M tokens.");
      return;
    }
    setBusy(true);
    try {
      const updated = await api.patchModel(model.id, {
        input_usd_per_1m: input,
        output_usd_per_1m: output,
      });
      setModels((previous) => previous.map((m) => (m.id === updated.id ? updated : m)));
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save those prices.");
    } finally {
      setBusy(false);
    }
  }

  async function toggleModel(model: ModelInfo) {
    setBusy(true);
    try {
      const updated = await api.patchModel(model.id, { enabled: !model.enabled });
      setModels((previous) => previous.map((m) => (m.id === updated.id ? updated : m)));
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update that model.");
    } finally {
      setBusy(false);
    }
  }

  async function saveRouting() {
    if (!routing) return;
    const split = (text: string) =>
      text.split(/[\n,]/).map((word) => word.trim()).filter(Boolean);
    setBusy(true);
    try {
      const saved = await api.patchRoutingSettings({
        long_prompt_chars: routing.long_prompt_chars,
        medium_prompt_chars: routing.medium_prompt_chars,
        multi_question_count: routing.multi_question_count,
        strong_score_threshold: routing.strong_score_threshold,
        strong_keywords: split(strongKeywords),
        cheap_keywords: split(cheapKeywords),
      });
      setRouting(saved);
      setStrongKeywords(saved.strong_keywords.join(", "));
      setCheapKeywords(saved.cheap_keywords.join(", "));
      setNotice("Routing rules saved. New requests use them right away.");
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save routing rules.");
    } finally {
      setBusy(false);
    }
  }

  async function purgeOldRequests() {
    const days = Number(purgeDays);
    if (!Number.isInteger(days) || days < 0 || days > 3650) {
      setError("Purge age must be a whole number of days between 0 and 3650.");
      return;
    }
    setBusy(true);
    try {
      const result = await api.purgeRequests(days);
      setConfirmPurge(false);
      setNotice(
        `Purged ${result.deleted} request${result.deleted === 1 ? "" : "s"} ` +
        `older than ${result.older_than_days} days.`,
      );
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Purge failed.");
    } finally {
      setBusy(false);
    }
  }

  async function exportConfig() {
    setBusy(true);
    try {
      const config = await api.exportConfig();
      const url = URL.createObjectURL(new Blob(
        [JSON.stringify(config, null, 2)], { type: "application/json" }));
      const link = document.createElement("a");
      link.href = url;
      link.download = "routewise-config.json";
      link.click();
      URL.revokeObjectURL(url);
      setNotice("Configuration exported. It holds no keys or webhook URLs.");
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Config export failed.");
    } finally {
      setBusy(false);
    }
  }

  async function importConfigFile(file: File) {
    setBusy(true);
    try {
      const parsed: unknown = JSON.parse(await file.text());
      const summary = await api.importConfig(parsed);
      const modelNames = summary.models_updated
        .map((model) => `${model.name} (${model.changes.join(", ")})`)
        .join("; ");
      setNotice(
        `Config imported. Routing ${summary.routing_updated
          ? `updated (${summary.routing_changes.join(", ")})`
          : "unchanged"}. ` +
        (modelNames ? `Models updated: ${modelNames}. ` : "No model changes. ") +
        `${summary.projects_ignored} exported project(s) ignored; ` +
        "projects and keys are never imported.");
      setRouting(null);
      await refresh();
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Config import failed.");
    } finally {
      setBusy(false);
    }
  }

  async function openDetail(id: number) {
    try {
      setDetail(await api.requestDetail(id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load that request.");
    }
  }

  const maxModelRequests = Math.max(1, ...(summary?.model_mix.map((m) => m.requests) ?? [1]));
  const latestRouted = evalRuns.find((run) => run.mode === "routed" && run.status === "completed");
  const latestPremium = evalRuns.find((run) => run.mode === "premium_only" && run.status === "completed");
  const evalPairs: { routed: EvalHistoryRun; premium: EvalHistoryRun }[] = [];
  for (let i = 0; i + 1 < evalHistory.length; i += 1) {
    if (evalHistory[i].mode === "routed" &&
        evalHistory[i + 1].mode === "premium_only") {
      evalPairs.push({ routed: evalHistory[i], premium: evalHistory[i + 1] });
      i += 1;
    }
  }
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
      {notice && <div className="notice">{notice}</div>}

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
            <>
              <label className="muted">
                Rate limit per minute for the demo project's key
                (blank = global default, 0 = unlimited)
                <input type="number" min="0" step="1" value={demoRateLimit}
                       placeholder="Global default"
                       onChange={(e) => setDemoRateLimit(e.target.value)} />
              </label>
              <button onClick={createDemoProject} disabled={busy}>Create demo project</button>
            </>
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
          {(summary?.model_mix ?? []).map((mix) => {
            const tokens = summary?.tokens_by_model.find(
              (row) => row.model === mix.model);
            return (
              <div key={mix.model}>
                <div className="bar-row">
                  <span>{mix.model} <em>{mix.tier}</em></span>
                  <div className="bar"><div style={{ width: `${(mix.requests / maxModelRequests) * 100}%` }} /></div>
                  <span>{mix.requests}</span>
                </div>
                {tokens && (
                  <p className="muted" style={{ margin: "0 0 8px" }}>
                    {tokens.input_tokens.toLocaleString()} tokens in ·{" "}
                    {tokens.output_tokens.toLocaleString()} out ·{" "}
                    {tokens.total_tokens.toLocaleString()} total
                    (provider-answered requests only)
                  </p>
                )}
              </div>
            );
          })}
          {summary?.model_mix.length === 0 && <p className="muted">No requests yet. Send one from Try it.</p>}
          <h2>Budget usage</h2>
          {(summary?.spend_by_project ?? []).map((project) => (
            <div className="bar-row" key={project.id}>
              <span>
                {project.name}
                {project.budget_period === "monthly" && (
                  <em> monthly{project.budget_period_start ? ` since ${project.budget_period_start}` : ""}</em>
                )}
                <em>
                  {" · "}
                  {project.rate_limit_per_minute === null
                    ? "global rate limit"
                    : project.rate_limit_per_minute === 0
                      ? "unlimited rate"
                      : `${project.rate_limit_per_minute} req/min per key`}
                </em>
              </span>
              <div className="bar budget"><div style={{ width: `${Math.min(100, project.budget_used_pct)}%` }} /></div>
              <span>{money(project.spent_usd)} / {money(project.budget_usd)}</span>
            </div>
          ))}
        </div>
      </section>

      <section className="panel" style={{ marginBottom: 14 }}>
        <h2>Budget alert deliveries</h2>
        <p className="muted">
          Every webhook attempt, newest first, delivered or not. A failed
          row shows the receiver's status code or the error, so a silent
          alert is visible instead of a mystery.
        </p>
        {deliveries.length === 0 ? (
          <p className="muted">
            No deliveries yet. They appear when a project with a webhook
            crosses 80% or 100% of its budget.
          </p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Project</th><th>Threshold</th><th>Period</th>
                <th>Result</th><th>Attempted</th>
              </tr>
            </thead>
            <tbody>
              {deliveries.map((delivery) => (
                <tr key={delivery.id}>
                  <td>{delivery.project}</td>
                  <td>{delivery.threshold_pct}%</td>
                  <td>{delivery.period ?? "lifetime"}</td>
                  <td>
                    {delivery.success
                      ? `Delivered${delivery.status_code ? ` · HTTP ${delivery.status_code}` : ""}`
                      : `Failed${delivery.status_code ? ` · HTTP ${delivery.status_code}` : ""}`}
                    {!delivery.success && delivery.error && (
                      <div className="muted">{delivery.error}</div>
                    )}
                  </td>
                  <td>
                    {delivery.attempted_at
                      ? new Date(delivery.attempted_at).toLocaleString()
                      : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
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
        <h2>Evaluation history</h2>
        <p className="muted">
          Past runs, oldest first. Each pair is one routed run and the
          premium-only run beside it; bars show quality, the table shows
          estimated cost.
        </p>
        {evalPairs.length === 0 ? (
          <p className="muted">No evaluation pairs yet. Run one above and it lands here.</p>
        ) : (
          <>
            <div className="history-chart">
              {evalPairs.map((pair) => (
                <div className="history-col" key={pair.routed.id}
                     title={`${pair.routed.created_at ? new Date(pair.routed.created_at).toLocaleString() : ""} routed ${Math.round((pair.routed.quality_score ?? 0) * 100)}% vs premium ${Math.round((pair.premium.quality_score ?? 0) * 100)}%`}>
                  <div className="history-bars">
                    <div className="history-routed"
                         style={{ height: `${(pair.routed.quality_score ?? 0) * 100}%` }} />
                    <div className="history-premium"
                         style={{ height: `${(pair.premium.quality_score ?? 0) * 100}%` }} />
                  </div>
                  <span className="daily-label">
                    {pair.routed.created_at ? pair.routed.created_at.slice(5, 10) : ""}
                  </span>
                </div>
              ))}
            </div>
            <p className="muted">Light bar: routed quality. Green bar: premium-only quality.</p>
            <table>
              <thead>
                <tr>
                  <th>Run</th><th>Routed quality</th><th>Premium quality</th>
                  <th>Routed est. cost</th><th>Premium est. cost</th>
                </tr>
              </thead>
              <tbody>
                {[...evalPairs].reverse().map((pair) => (
                  <tr key={pair.routed.id}>
                    <td>{pair.routed.created_at
                      ? new Date(pair.routed.created_at).toLocaleString() : "—"}</td>
                    <td>{Math.round((pair.routed.quality_score ?? 0) * 100)}% · {pair.routed.passed_count}/{pair.routed.prompt_count}</td>
                    <td>{Math.round((pair.premium.quality_score ?? 0) * 100)}% · {pair.premium.passed_count}/{pair.premium.prompt_count}</td>
                    <td>{money(pair.routed.estimated_cost_usd)}</td>
                    <td>{money(pair.premium.estimated_cost_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </section>

      <section className="panel" style={{ marginBottom: 14 }}>
        <h2>Routing rules</h2>
        <p className="muted">
          How auto routing decides. Longer prompts, more questions, and
          strong keywords add score; cheap keywords pull it back down.
          At the strong score threshold, the request goes to a strong
          model. Changes apply to new requests right away.
        </p>
        {routing ? (
          <>
            <div className="routing-grid">
              <label>Medium prompt over (characters)
                <input type="number" min="1" value={routing.medium_prompt_chars}
                       onChange={(e) => setRouting({ ...routing, medium_prompt_chars: Number(e.target.value) })} />
              </label>
              <label>Long prompt over (characters)
                <input type="number" min="1" value={routing.long_prompt_chars}
                       onChange={(e) => setRouting({ ...routing, long_prompt_chars: Number(e.target.value) })} />
              </label>
              <label>Multiple questions at
                <input type="number" min="1" value={routing.multi_question_count}
                       onChange={(e) => setRouting({ ...routing, multi_question_count: Number(e.target.value) })} />
              </label>
              <label>Strong score threshold
                <input type="number" min="1" value={routing.strong_score_threshold}
                       onChange={(e) => setRouting({ ...routing, strong_score_threshold: Number(e.target.value) })} />
              </label>
            </div>
            <label className="routing-label">Strong keywords, comma separated
              <textarea rows={3} value={strongKeywords}
                        onChange={(e) => setStrongKeywords(e.target.value)} />
            </label>
            <label className="routing-label">Cheap keywords, comma separated
              <textarea rows={2} value={cheapKeywords}
                        placeholder="None by default. Add words that should stay cheap."
                        onChange={(e) => setCheapKeywords(e.target.value)} />
            </label>
            <button onClick={saveRouting} disabled={busy}>Save routing rules</button>
          </>
        ) : (
          <p className="muted">Loading routing rules.</p>
        )}
      </section>

      <section className="panel" style={{ marginBottom: 14 }}>
        <h2>Models</h2>
        <p className="muted">
          The catalogue routing chooses from. Prices are estimates in dollars
          per 1M tokens; saving new prices keeps the old ones for past cost
          estimates. Disabled models are skipped, and the skip is logged.
        </p>
        <table>
          <thead>
            <tr><th>Model</th><th>Tier</th><th>Input $/1M</th><th>Output $/1M</th><th></th><th></th></tr>
          </thead>
          <tbody>
            {models.map((model) => {
              const draft = priceDrafts[model.id] ?? {
                input: String(model.input_usd_per_1m ?? ""),
                output: String(model.output_usd_per_1m ?? ""),
              };
              return (
                <tr key={model.id} className={model.enabled ? "" : "row-disabled"}>
                  <td>
                    {model.name}
                    <div className="muted">
                      {model.provider}{model.is_premium_baseline ? " · premium baseline" : ""}
                      {model.enabled ? "" : " · disabled"}
                    </div>
                  </td>
                  <td>{model.tier}</td>
                  <td>
                    <input className="price-input" type="number" min="0" step="0.001"
                           aria-label={`Input price for ${model.name}`}
                           value={draft.input}
                           onChange={(e) => setPriceDrafts((previous) => ({
                             ...previous,
                             [model.id]: { ...draft, input: e.target.value },
                           }))} />
                  </td>
                  <td>
                    <input className="price-input" type="number" min="0" step="0.001"
                           aria-label={`Output price for ${model.name}`}
                           value={draft.output}
                           onChange={(e) => setPriceDrafts((previous) => ({
                             ...previous,
                             [model.id]: { ...draft, output: e.target.value },
                           }))} />
                  </td>
                  <td><button disabled={busy} onClick={() => savePrices(model)}>Save prices</button></td>
                  <td>
                    <button disabled={busy} onClick={() => toggleModel(model)}>
                      {model.enabled ? "Disable" : "Enable"}
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {models.length === 0 && <p className="muted">No models in the catalogue yet.</p>}
      </section>

      <section className="panel" style={{ marginBottom: 14 }}>
        <h2>Configuration</h2>
        <p className="muted">
          Export the routing rules, model catalogue with estimated prices,
          and project definitions as JSON, or import a file exported
          earlier. Exports hold no API keys and no webhook URLs, and
          importing never creates projects or keys; it applies routing
          settings and model pricing/enabled state only.
        </p>
        <p>
          <button onClick={exportConfig} disabled={busy}>Export configuration</button>{" "}
          <label className="muted">
            Import:{" "}
            <input type="file" accept="application/json,.json" disabled={busy}
                   style={{ width: "auto", display: "inline-block", marginBottom: 0 }}
                   onChange={(e) => {
                     const file = e.target.files?.[0];
                     if (file) void importConfigFile(file);
                     e.target.value = "";
                   }} />
          </label>
        </p>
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
        <div className="purge-row">
          <span>Delete log rows older than</span>
          <input type="number" min="0" max="3650" value={purgeDays}
                 aria-label="Purge age in days"
                 onChange={(e) => { setPurgeDays(e.target.value); setConfirmPurge(false); }} />
          <span>days</span>
          {!confirmPurge ? (
            <button disabled={busy} onClick={() => setConfirmPurge(true)}>
              Purge old requests
            </button>
          ) : (
            <>
              <span className="muted">
                This permanently deletes those rows and their cost history.
              </span>
              <button disabled={busy} onClick={purgeOldRequests}>Confirm purge</button>
              <button disabled={busy} onClick={() => setConfirmPurge(false)}>Cancel</button>
            </>
          )}
        </div>
        <table>
          <thead>
            <tr><th>Prompt</th><th>Model</th><th>Status</th><th>Tokens</th><th>Est. cost</th><th>Latency</th><th>Why this model</th></tr>
          </thead>
          <tbody>
            {(requests?.items ?? []).map((item) => (
              <tr key={item.id} className="row-clickable" title="Open request detail"
                  onClick={() => openDetail(item.id)}>
                <td>{item.prompt_preview}</td>
                <td>{item.model ?? "—"}</td>
                <td>
                  {item.status}
                  {item.cache_type === "similarity" && item.similarity !== null &&
                    <div className="muted">near-duplicate · {item.similarity.toFixed(2)}</div>}
                  {item.cache_type === "exact" && <div className="muted">exact match</div>}
                </td>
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

      {detail && (
        <div className="drawer-backdrop" onClick={() => setDetail(null)}>
          <aside className="drawer" onClick={(e) => e.stopPropagation()}
                 aria-label="Request detail">
            <div className="drawer-head">
              <h2>Request #{detail.id}</h2>
              <button onClick={() => setDetail(null)}>Close</button>
            </div>
            <p className="muted">
              {detail.project} · {detail.provider ?? "no provider"} ·{" "}
              {detail.model ?? "no model"}{detail.tier ? ` · ${detail.tier} tier` : ""} ·{" "}
              {detail.status}
              {detail.created_at && ` · ${new Date(detail.created_at).toLocaleString()}`}
            </p>
            <h3>Prompt</h3>
            <p className="drawer-text">
              {detail.redacted
                ? "Not stored. Prompt logging is off (LOG_PROMPTS=0), so only the hash was kept."
                : detail.prompt}
            </p>
            <h3>Answer</h3>
            <p className="drawer-text">
              {detail.redacted
                ? "Not stored, same as the prompt."
                : detail.answer || "No answer was returned."}
            </p>
            <h3>Why this model</h3>
            <p className="drawer-text">{detail.routing_reason}</p>
            {detail.fallback_chain.length > 0 && (
              <>
                <h3>Fallback chain</h3>
                <ol className="drawer-chain">
                  {detail.fallback_chain.map((step, index) => (
                    <li key={index}>{step}</li>
                  ))}
                </ol>
              </>
            )}
            <h3>Cache</h3>
            <p className="drawer-text">
              {detail.cache_hit
                ? detail.cache_type === "similarity"
                  ? `Near-duplicate hit, similarity ${detail.similarity?.toFixed(2) ?? "—"}. Served free.`
                  : "Exact-prompt hit. Served free."
                : "No cache hit; a provider answered."}
            </p>
            <h3>Tokens and cost</h3>
            <p className="drawer-text">
              {detail.input_tokens} in → {detail.output_tokens} out ·{" "}
              {money(detail.estimated_cost_usd)} estimated ·{" "}
              premium-only would be {money(detail.premium_cost_usd)} ·{" "}
              {detail.latency_ms} ms
            </p>
            {detail.error && (
              <>
                <h3>Error</h3>
                <p className="drawer-text">{detail.error}</p>
              </>
            )}
          </aside>
        </div>
      )}

      <footer>Costs are estimates from stored list prices, not billing data.</footer>
    </main>
  );
}
