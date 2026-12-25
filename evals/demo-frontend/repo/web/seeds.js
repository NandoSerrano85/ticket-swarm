// The list of seeds on the home page, from /data/seeds.json.
const table = document.getElementById("seeds");
const state = document.getElementById("state");

function show(seeds) {
  const rows = seeds.map((s) => {
    const row = document.createElement("tr");
    const seed = document.createElement("th");
    seed.scope = "row";
    seed.textContent = s.seed;
    const packets = document.createElement("td");
    packets.className = "num";
    packets.textContent = s.packets;
    row.append(seed, packets);
    return row;
  });
  table.tBodies[0].replaceChildren(...rows);
  table.hidden = rows.length === 0;
  state.hidden = rows.length > 0;
  state.textContent = rows.length ? "" : "No seeds yet. Be the first to offer some.";
}

async function load() {
  try {
    const answer = await fetch("/data/seeds.json");
    if (!answer.ok) throw new Error(answer.status);
    show(await answer.json());
  } catch {
    state.hidden = false;
    state.textContent = "The list could not be loaded. Try again in a moment.";
  }
}

load();
