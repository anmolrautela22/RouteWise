// RouteWise from JavaScript, using only the built-in fetch (Node 18+).
//
// Start the gateway first (mock mode needs no provider keys), then:
//
//     node examples/javascript_client.mjs
//
// Environment:
//     ROUTEWISE_BASE_URL    default http://localhost:8000
//     ROUTEWISE_API_KEY     optional; without it a demo project is
//                           created and its one-time key is used
//     ROUTEWISE_ADMIN_TOKEN optional; sent when creating the project
//                           if the gateway has ADMIN_TOKEN set

const BASE_URL = process.env.ROUTEWISE_BASE_URL ?? "http://localhost:8000";
const ADMIN_TOKEN = process.env.ROUTEWISE_ADMIN_TOKEN ?? "";

class RouteWiseError extends Error {
  constructor(status, detail) {
    super(`HTTP ${status}: ${detail}`);
    this.status = status;
    this.detail = detail;
  }
}

async function request(method, path, { body, apiKey, admin } = {}) {
  const headers = { "Content-Type": "application/json" };
  if (apiKey) headers.Authorization = `Bearer ${apiKey}`;
  if (admin && ADMIN_TOKEN) headers["X-Admin-Token"] = ADMIN_TOKEN;
  let response;
  try {
    response = await fetch(BASE_URL + path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    throw new RouteWiseError(
      0, `cannot reach ${BASE_URL} (${error.message}); ` +
         "is the gateway running?");
  }
  if (!response.ok) {
    // Errors come back as {"detail": "..."} with a useful message:
    // 401 bad key, 402 budget exceeded, 429 rate limited.
    const payload = await response.json().catch(() => ({}));
    throw new RouteWiseError(response.status,
                             payload.detail ?? response.statusText);
  }
  return response.json();
}

// Create a project; the returned api_key is shown only once.
export function createProject(name = "javascript-example", budgetUsd = 1.0,
                              budgetPeriod = "monthly") {
  return request("POST", "/projects", {
    admin: true,
    body: { name, budget_usd: budgetUsd, budget_period: budgetPeriod },
  });
}

// One prompt through the router, with the routing reason back.
export function chat(apiKey, prompt, tier = "auto", maxTokens = 256) {
  return request("POST", "/v1/chat", {
    apiKey,
    body: { prompt, tier, max_tokens: maxTokens },
  });
}

// OpenAI-shaped chat completions; routing details ride along.
export function completions(apiKey, prompt, model = "auto") {
  return request("POST", "/v1/chat/completions", {
    apiKey,
    body: { model, messages: [{ role: "user", content: prompt }] },
  });
}

// Yield answer pieces from the Server-Sent Events stream.
export async function* streamCompletions(apiKey, prompt, model = "auto") {
  const response = await fetch(BASE_URL + "/v1/chat/completions", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${apiKey}`,
    },
    body: JSON.stringify({
      model,
      stream: true,
      messages: [{ role: "user", content: prompt }],
    }),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new RouteWiseError(response.status,
                             payload.detail ?? response.statusText);
  }
  const decoder = new TextDecoder();
  let buffer = "";
  for await (const bytes of response.body) {
    buffer += decoder.decode(bytes, { stream: true });
    let newline;
    while ((newline = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, newline).trim();
      buffer = buffer.slice(newline + 1);
      if (!line.startsWith("data:")) continue;
      const data = line.slice("data:".length).trim();
      if (data === "[DONE]") return;
      const chunk = JSON.parse(data);
      const piece = chunk.choices[0].delta.content ?? "";
      if (piece) yield piece;
    }
  }
}

async function main() {
  let apiKey = process.env.ROUTEWISE_API_KEY ?? "";
  if (!apiKey) {
    const project = await createProject();
    apiKey = project.api_key;
    console.log(
      `Created project ${project.name} ` +
      `(budget $${project.budget_usd.toFixed(2)} ` +
      `${project.budget_period}); key shown once, ` +
      "set ROUTEWISE_API_KEY to reuse it.");
  }

  const result = await chat(apiKey, "Say hello in one line.");
  console.log(`\nChat (${result.model}, ${result.tier} tier): ` +
              result.answer);
  console.log(`Why: ${result.routing_reason}`);
  console.log(`Estimated cost: $${result.estimated_cost_usd.toFixed(6)}`);

  const reply = await completions(
    apiKey, "Prove step by step why caching saves money here.");
  console.log(`\nCompletions (${reply.model}): ` +
              reply.choices[0].message.content);
  console.log(`Routed as: ${reply.routewise.tier} tier, ` +
              `cache hit: ${reply.routewise.cache_hit}`);

  process.stdout.write("\nStreaming: ");
  for await (const piece of streamCompletions(
      apiKey, "Count to three, briefly.")) {
    process.stdout.write(piece);
  }
  console.log();

  // Error handling: a bad key is a clean 401 with a readable detail.
  try {
    await chat("not-a-real-key", "Say hello.");
  } catch (error) {
    console.log(`\nExpected error demo: ${error.message}`);
  }
}

main().catch((error) => {
  console.error(error.message);
  process.exit(1);
});
