const token = location.hash.slice(1);
const text = document.getElementById("text"), go = document.getElementById("go");
history.replaceState(null, "", "/login"); // keep the link out of the browser's history
if (token) {
  text.textContent = "You're one click away.";
  go.hidden = false;
}
go.onclick = async () => {
  go.disabled = true;
  try {
    const r = await fetch("/api/login", {
      method: "POST", headers: { "Content-Type": "application/json", "X-Dashboard": "1" }, body: JSON.stringify({ token }),
    });
    if (r.ok) return location.replace("/");
    text.textContent = (await r.json()).error;
    go.hidden = true;
  } catch {
    text.textContent = "The bot isn't answering. Check it's running and try again.";
    go.disabled = false;
  }
};
