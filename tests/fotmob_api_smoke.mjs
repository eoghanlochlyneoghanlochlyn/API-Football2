const BASE = "https://www.fotmob.com/api/data/";
const headers = {
  "User-Agent": "Mozilla/5.0 (compatible; API-Football2-FotMob-SmokeTest/1.0)",
  "Accept": "application/json, text/plain, */*",
};

function dateKey(offsetDays = 0) {
  const d = new Date();
  d.setUTCDate(d.getUTCDate() - offsetDays);
  return d.toISOString().slice(0, 10).replaceAll("-", "");
}

async function get(path, params = {}) {
  const url = new URL(path, BASE);
  for (const [key, value] of Object.entries(params)) {
    url.searchParams.set(key, String(value));
  }

  console.log(`\nGET ${url}`);
  const response = await fetch(url, { headers, signal: AbortSignal.timeout(20000) });
  const contentType = response.headers.get("content-type") ?? "";
  const body = await response.text();

  console.log(`HTTP ${response.status} ${response.statusText}`);
  console.log(`Content-Type: ${contentType || "(missing)"}`);
  console.log(`Cache-Control: ${response.headers.get("cache-control") ?? "(missing)"}`);

  if (!response.ok) {
    console.error(`Response body: ${body.slice(0, 600)}`);
    throw new Error(`FotMob returned HTTP ${response.status} for ${url.pathname}`);
  }
  if (!contentType.toLowerCase().includes("json")) {
    console.error(`Response body: ${body.slice(0, 300)}`);
    throw new Error(`Expected JSON but received "${contentType}"`);
  }

  try {
    return JSON.parse(body);
  } catch {
    throw new Error("FotMob returned invalid JSON");
  }
}

async function main() {
  let selectedMatch = null;
  let selectedDate = null;

  // Check today first, then move back only as far as needed to find a match.
  for (let offset = 0; offset < 4 && !selectedMatch; offset += 1) {
    const date = dateKey(offset);
    const data = await get("matches", { date });
    if (!Array.isArray(data.leagues)) {
      throw new Error('The "matches" response has no leagues array');
    }

    const matches = data.leagues.flatMap((league) => league.matches ?? []);
    console.log(`Found ${matches.length} matches across ${data.leagues.length} leagues for ${date}`);
    if (matches.length) {
      selectedMatch = matches.find((match) => match.status?.finished) ?? matches[0];
      selectedDate = date;
    }
  }

  if (!selectedMatch) {
    throw new Error("No match found in the last four UTC dates; cannot test matchDetails");
  }

  console.log(`\nSelected match: ${selectedMatch.home?.name} vs ${selectedMatch.away?.name}`);
  console.log(`Match ID: ${selectedMatch.id} | Date: ${selectedDate}`);

  const details = await get("matchDetails", { matchId: selectedMatch.id });
  if (!details.general || !details.header || !details.content) {
    throw new Error("matchDetails returned HTTP 200 but its expected data sections are missing");
  }

  console.log("\nPASS: FotMob endpoints returned valid JSON.");
  console.log(`Match details loaded for ID ${selectedMatch.id}.`);
  console.log(`League: ${details.general.leagueName ?? "not provided"}`);
  console.log(`Coverage level: ${details.general.coverageLevel ?? "not provided"}`);
}

main().catch((error) => {
  console.error("\nFAIL:", error?.stack ?? error);
  process.exitCode = 1;
});
