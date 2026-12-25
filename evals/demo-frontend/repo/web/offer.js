// Sends the offer form to /api/offers. The server checks it and answers with what is wrong, by field.
const form = document.getElementById("offer");

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const typed = new FormData(form);
  const packets = typed.get("packets").trim();
  const offer = {
    seed: typed.get("seed"),
    packets: /^\d+$/.test(packets) ? Number(packets) : packets,
    member: typed.get("member"),
  };
  const answer = await fetch("/api/offers", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(offer),
  });
  if (answer.ok) location.assign("/");
});
