// The "Orodja" dialog, opened from the header or the "Več" menu on every screen size.
const PANEL_ID = "gm-tools-panel";
let returnFocus = null;

function closeMenu() {
  const panel = document.getElementById(PANEL_ID);
  if (!panel?.classList.contains("open")) return;
  panel.classList.remove("open");
  returnFocus?.focus?.();
}

function openMenu() {
  returnFocus = document.activeElement;
  const panel = document.getElementById(PANEL_ID);
  panel?.classList.add("open");
  panel?.querySelector(".gm-tools-close")?.focus();
}

const TOOLS = {
  pos: () => window.location.assign("/pos.html"),
  backup: () => window.GrowMasterBackup?.open(),
  license: () => window.dispatchEvent(new Event("growmaster:open-license")),
};

function install() {
  if (document.getElementById(PANEL_ID)) return;
  document.head.insertAdjacentHTML("beforeend", `<style>
    #${PANEL_ID}{display:none;position:fixed;inset:0;z-index:1500;align-items:center;justify-content:center;padding:18px;background:rgba(7,17,13,.54);backdrop-filter:blur(3px)}
    #${PANEL_ID}.open{display:flex}
    .gm-tools-sheet{width:min(560px,100%);background:#fff;border-radius:20px;padding:20px;box-shadow:0 26px 80px rgba(10,35,26,.28)}
    .gm-tools-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:14px}.gm-tools-head h2{margin:0;color:#143c2f}
    .gm-tools-close{border:0;background:#e8f0eb;color:#143c2f;border-radius:999px;width:44px;height:44px;font-size:24px;line-height:1}
    .gm-tools-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
    .gm-tool{min-height:96px;border:1px solid #dce7df;border-radius:14px;background:#f3f7f4;color:#143c2f;padding:14px 12px;display:grid;align-content:center;gap:6px;text-align:left;font-weight:800}
    .gm-tool:hover{border-color:#8ebaa2;background:#edf6f0}.gm-tool small{font-weight:600;color:#597267}
    @media (max-width:620px){#${PANEL_ID}{align-items:flex-end;padding:0}.gm-tools-sheet{border-radius:20px 20px 0 0;padding-bottom:calc(20px + env(safe-area-inset-bottom))}.gm-tools-grid{grid-template-columns:1fr}.gm-tool{min-height:64px}}
  </style>`);
  document.body.insertAdjacentHTML("beforeend", `
    <aside id="${PANEL_ID}" role="dialog" aria-modal="true" aria-label="GrowMaster orodja">
      <div class="gm-tools-sheet">
        <div class="gm-tools-head"><h2>Orodja</h2><button class="gm-tools-close" type="button" aria-label="Zapri">×</button></div>
        <div class="gm-tools-grid">
          <button class="gm-tool" type="button" data-tool="pos"><span>POS</span><small>Prodaja na lokaciji</small></button>
          <button class="gm-tool" type="button" data-tool="backup"><span>Varnostna kopija</span><small>Shrani ali obnovi podatke</small></button>
          <button class="gm-tool" type="button" data-tool="license"><span>Licenca</span><small>Stanje in aktivacija</small></button>
        </div>
      </div>
    </aside>`);
  const panel = document.getElementById(PANEL_ID);
  panel.addEventListener("click", (event) => {
    if (event.target === panel || event.target.closest(".gm-tools-close")) { closeMenu(); return; }
    const tool = event.target.closest("[data-tool]")?.dataset.tool;
    if (tool) { closeMenu(); TOOLS[tool](); }
  });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeMenu(); });
  window.addEventListener("growmaster:open-tools", openMenu);
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", install, { once: true });
else install();
