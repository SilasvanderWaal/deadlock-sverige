// Kopiera build (matchsidan och build-sidorna): koden klistras in i spelets Build Editor. navigator.clipboard kräver
// https eller localhost, så över vanlig http i hemnätverket används den äldre execCommand-vägen.
document.querySelectorAll(".copy-build").forEach((button) => button.addEventListener("click", async () => {
  const code = button.dataset.code;
  let ok = false;
  try {
    await navigator.clipboard.writeText(code);
    ok = true;
  } catch (e) {
    const area = document.createElement("textarea");
    area.value = code;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    try { ok = document.execCommand("copy"); } catch (e2) { ok = false; }
    area.remove();
  }
  const label = button.dataset.label || (button.dataset.label = button.textContent);
  button.textContent = ok ? "Kopierad. Klistra in i Build Editor" : "Kunde inte kopiera";
  button.classList.toggle("copy-build--done", ok);
  clearTimeout(button._reset);
  button._reset = setTimeout(() => { button.textContent = label; button.classList.remove("copy-build--done"); }, 4000);
}));
