(() => {
"use strict";
// impede que o app seja aberto dentro de outro site (clickjacking)
if (window.top !== window.self) { document.body.textContent = "Abra o ShiftFlow diretamente em gabiottoni.github.io/shiftflow"; return; }
const C = window.SHIFTFLOW_CONFIG;
const sb = window.supabase.createClient(C.supabaseUrl, C.supabaseKey, {
  auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true },
});
const $app = document.getElementById("app");

// ---------------------------------------------------------------- utilitários
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pad = (n) => String(n).padStart(2, "0");
const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const parse = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
const addDays = (s, n) => { const d = parse(s); d.setDate(d.getDate() + n); return iso(d); };
const br = (s) => (s ? s.split("-").reverse().join("/") : "");
const wdOf = (s) => (parse(s).getDay() + 6) % 7; // 0 = segunda
const WD = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"];
const WDL = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"];
const today = () => iso(new Date());
const nextMonday = () => { const d = new Date(); d.setDate(d.getDate() + ((7 - ((d.getDay() + 6) % 7)) % 7 || 7)); return iso(d); };
const slug = (s) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "funcao";
const HR_ROLES = ["owner", "hr_admin", "hr_analyst"];

const S = { session: null, tenant: null, est: null, role: null };
let pollTimer = null;
let kickTimer = null;

function toast(msg, bad = false) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.className = "on" + (bad ? " bad" : "");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.className = ""), 4200);
}

function errMsg(e) {
  const m = (e && (e.message || e.error_description)) || String(e);
  if (/Invalid login credentials/i.test(m)) return "E-mail ou senha incorretos.";
  if (/already registered|already been registered/i.test(m)) return "Este e-mail já tem uma conta. Use “Entrar”.";
  if (/Email not confirmed/i.test(m)) return "Confirme seu e-mail pelo link que enviamos antes de entrar.";
  if (/Password should be at least/i.test(m)) return "A senha precisa ter pelo menos 8 caracteres.";
  if (/rate limit/i.test(m)) return "Muitas tentativas seguidas. Aguarde alguns minutos e tente de novo.";
  if (/periods_no_overlap/.test(m)) return "Já existe um período que cobre essas datas.";
  if (/contracts_no_overlap/.test(m)) return "Essa pessoa já tem contrato nessas datas.";
  if (/employees_tenant_id_employee_code_key/.test(m)) return "Essa matrícula já está em uso.";
  if (/job_positions_tenant_id_code_key/.test(m)) return "Já existe uma função com esse nome.";
  if (/violates foreign key/.test(m)) return "Não dá para apagar: existem registros ligados a este item.";
  if (/_len"|_len\b|rule_params_valid|cov_max_staff|abs_span|check constraint/.test(m)) return "Algum valor está fora do permitido (texto longo demais ou número inválido).";
  if (/row-level security|permission denied|42501/i.test(m)) return "Você não tem permissão para fazer isso.";
  return m;
}

async function q(p) { const { data, error } = await p; if (error) throw error; return data; }

async function fetchAll(build) {
  const out = []; const size = 1000;
  for (let from = 0; ; from += size) {
    const rows = await q(build().range(from, from + size - 1));
    out.push(...rows);
    if (rows.length < size) return out;
  }
}

function busy(btn, on, label) {
  if (!btn) return;
  if (on) { btn.dataset.l = btn.textContent; btn.textContent = label || "Aguarde…"; btn.disabled = true; }
  else { btn.textContent = btn.dataset.l || btn.textContent; btn.disabled = false; }
}

function onSubmit(id, fn) {
  const f = document.getElementById(id);
  if (!f) return;
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const b = f.querySelector("button[type=submit]");
    const out = f.querySelector(".err");
    if (out) out.textContent = "";
    busy(b, true);
    try { await fn(new FormData(f), f); }
    catch (e) { if (out) out.textContent = errMsg(e); else toast(errMsg(e), true); }
    finally { busy(b, false); }
  });
}

function kickWorker() {
  if (!C.workerUrl) return;
  fetch(C.workerUrl.replace(/\/$/, "") + "/run", { method: "POST", mode: "no-cors" }).catch(() => {});
}

// ---------------------------------------------------------------- sessão e contexto
async function loadContext() {
  S.tenant = S.est = S.role = null; S.companies = [];
  if (!S.session) return;
  const m = await q(sb.from("tenant_memberships").select("role, tenant_id, tenants(name)").eq("user_id", S.session.user.id));
  if (!m.length) return;
  // um login pode ter várias empresas; lembra a última escolhida neste aparelho
  S.companies = m.map((x) => ({ id: x.tenant_id, name: x.tenants ? x.tenants.name : "", role: x.role }))
    .sort((a, b) => a.name.localeCompare(b.name, "pt-BR"));
  let saved = null;
  try { saved = localStorage.getItem("sf.tenant." + S.session.user.id); } catch (e) { /* armazenamento indisponível */ }
  const mine = m.find((x) => x.tenant_id === saved) || m.find((x) => HR_ROLES.includes(x.role)) || m[0];
  S.role = mine.role;
  S.tenant = { id: mine.tenant_id, name: mine.tenants ? mine.tenants.name : "" };
  const ests = await q(sb.from("establishments").select("id,name,timezone,week_start,sunday_policy").eq("tenant_id", S.tenant.id).order("created_at"));
  S.est = ests[0] || null;
}

function stopTimers() { clearInterval(pollTimer); clearInterval(kickTimer); pollTimer = kickTimer = null; }

async function route() {
  stopTimers();
  S.onAuthScreen = false;
  if (!S.session) return renderAuth();
  if (!S.tenant || location.hash === "#nova-empresa") return renderOnboarding();
  if (!HR_ROLES.includes(S.role)) return shell("", `<div class="empty">Seu acesso é de ${esc(S.role)}. O portal do funcionário chega em breve.</div>`);
  const h = location.hash.replace(/^#\/?/, "");
  try {
    if (h.startsWith("periodo/")) return await renderPeriod(h.split("/")[1]);
    if (h === "equipe") return await renderTeam();
    if (h === "funcoes") return await renderPositions();
    if (h === "regras") return await renderRules();
    return await renderPeriods();
  } catch (e) {
    shell("", `<div class="empty">Não foi possível carregar: ${esc(errMsg(e))}</div>`);
  }
}

function shell(active, html) {
  const nav = [["escalas", "Escalas"], ["equipe", "Equipe"], ["funcoes", "Funções e turnos"], ["regras", "Regras e feriados"]];
  $app.innerHTML = `
  <header class="top"><div class="wrap">
    <div class="brand">Shift<b>Flow</b></div>
    <nav class="nav" aria-label="Seções">${nav.map(([k, l]) => `<a href="#${k}" ${active === k ? 'aria-current="page"' : ""}>${l}</a>`).join("")}</nav>
    <div class="who">${S.companies.length > 1
      ? `<select id="sw-company" aria-label="Empresa">${S.companies.map((c) => `<option value="${esc(c.id)}" ${c.id === S.tenant.id ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select>`
      : `<span>${esc(S.tenant.name)}</span>`}<span>· ${esc(S.est ? S.est.name : "")}</span>
      <a class="btn ghost" href="#nova-empresa">+ Empresa</a><button class="btn ghost" id="logout">Sair</button></div>
  </div></header>
  <main>${html}</main>`;
  document.getElementById("logout").onclick = async () => { await sb.auth.signOut(); };
  const sw = document.getElementById("sw-company");
  if (sw) sw.onchange = () => switchCompany(sw.value, "escalas");
}

async function switchCompany(id, hash) {
  try { localStorage.setItem("sf.tenant." + S.session.user.id, id); } catch (e) { /* armazenamento indisponível */ }
  try { await loadContext(); } catch (e) { toast(errMsg(e), true); }
  if (location.hash === "#" + hash) route(); else location.hash = hash;
}

// ---------------------------------------------------------------- login e cadastro
function renderAuth(mode = "login", note = "") {
  S.onAuthScreen = true;
  const mini = [0,0,1,1,0,0,0, 0,1,0,0,0,1,0, 1,0,0,0,0,0,1].map((f) => `<i class="${f ? "f" : ""}"></i>`).join("");
  $app.innerHTML = `
  <div class="auth">
    <section class="art">
      <div class="brand">Shift<b>Flow</b></div>
      <div class="stack">
        <div class="big">Escala de folgas pronta, conferida e dentro da lei.</div>
        <p class="muted">Cadastre a equipe, diga quantas pessoas precisa por dia e o ShiftFlow monta as folgas respeitando o 5x2, as 42h semanais e o rodízio de domingos.</p>
        <div class="mini" aria-hidden="true">${mini}</div>
      </div>
      <p class="small muted">Versão piloto</p>
    </section>
    <section class="pane"><div class="box">
      <div class="tabs" role="group" aria-label="Acesso">
        <button class="tab" data-m="login" aria-pressed="${mode === "login"}">Entrar</button>
        <button class="tab" data-m="signup" aria-pressed="${mode === "signup"}">Criar conta</button>
      </div>
      ${note ? `<div class="panel">${note}</div>` : ""}
      ${mode === "reset" ? `
      <form id="f-reset" class="form">
        <h2>Recuperar senha</h2>
        <label>E-mail<input name="email" type="email" required autocomplete="email"></label>
        <button class="btn pri" type="submit">Enviar link</button>
        <p class="err"></p>
        <button class="btn ghost" type="button" data-m="login">Voltar</button>
      </form>` : `
      <form id="f-auth" class="form">
        <h2>${mode === "login" ? "Entrar" : "Criar conta da empresa"}</h2>
        <label>E-mail<input name="email" type="email" required autocomplete="email"></label>
        <label>Senha<input name="password" type="password" required minlength="8" autocomplete="${mode === "login" ? "current-password" : "new-password"}"></label>
        ${mode === "signup" ? `<p class="small muted">Mínimo de 8 caracteres. Depois de criar a conta, confirme pelo link enviado ao seu e-mail.</p>` : ""}
        <button class="btn pri" type="submit">${mode === "login" ? "Entrar" : "Criar conta"}</button>
        <p class="err"></p>
        ${mode === "login" ? `<button class="btn ghost" type="button" data-m="reset">Esqueci minha senha</button>` : ""}
      </form>`}
    </div></section>
  </div>`;
  $app.querySelectorAll("[data-m]").forEach((b) => (b.onclick = () => renderAuth(b.dataset.m)));
  const redirect = location.origin + location.pathname;
  onSubmit("f-auth", async (fd) => {
    const email = fd.get("email").trim(), password = fd.get("password");
    if (mode === "login") {
      await q(sb.auth.signInWithPassword({ email, password }));
    } else {
      const data = await q(sb.auth.signUp({ email, password, options: { emailRedirectTo: redirect } }));
      if (!data.session) renderAuth("login", `<b>Quase lá!</b> Enviamos um link de confirmação para <b>${esc(email)}</b>. Abra o e-mail, clique no link e depois entre aqui.`);
    }
  });
  onSubmit("f-reset", async (fd) => {
    await q(sb.auth.resetPasswordForEmail(fd.get("email").trim(), { redirectTo: redirect }));
    renderAuth("login", "Se o e-mail tiver conta, você vai receber um link para criar uma nova senha.");
  });
}

function renderNewPassword() {
  $app.innerHTML = `<div class="wrap sec"><form id="f-np" class="form panel" style="max-width:420px">
    <h2>Nova senha</h2>
    <label>Nova senha<input name="password" type="password" minlength="8" required autocomplete="new-password"></label>
    <button class="btn pri" type="submit">Salvar</button><p class="err"></p></form></div>`;
  onSubmit("f-np", async (fd) => {
    await q(sb.auth.updateUser({ password: fd.get("password") }));
    toast("Senha alterada.");
    location.hash = "escalas"; route();
  });
}

function renderOnboarding() {
  const zones = [["America/Sao_Paulo", "Brasília (SP, RJ, MG, Sul, GO, DF, BA, NE)"], ["America/Manaus", "Amazonas"], ["America/Cuiaba", "Mato Grosso e MS"], ["America/Belem", "Pará e Amapá"], ["America/Porto_Velho", "Rondônia"], ["America/Boa_Vista", "Roraima"], ["America/Rio_Branco", "Acre"], ["America/Noronha", "Fernando de Noronha"]];
  $app.innerHTML = `
  <div class="band"><div class="wrap"><div class="brand">Shift<b>Flow</b></div></div></div>
  <div class="wrap sec"><form id="f-onb" class="form panel" style="max-width:560px">
    <h1>${S.companies.length ? "Cadastrar outra empresa" : "Cadastre sua empresa"}</h1>
    <p class="muted">${S.companies.length ? "A nova empresa fica separada das outras: equipe, regras e escalas próprias. Você troca de empresa no topo da tela." : "Leva um minuto. Você poderá cadastrar a equipe logo depois."}</p>
    <label>Nome da empresa<input name="company" required minlength="2" placeholder="Ex.: Mercado Bom Preço"></label>
    <label>Nome da unidade (loja, filial)<input name="est" required minlength="2" placeholder="Ex.: Loja Centro"></label>
    <label>Fuso horário<select name="tz">${zones.map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select></label>
    <button class="btn pri" type="submit">Cadastrar e continuar</button>
    <p class="err"></p>
    ${S.companies.length ? `<a class="btn ghost" href="#escalas">Voltar</a>` : `<button class="btn ghost" type="button" id="out">Sair</button>`}
  </form></div>`;
  const out = document.getElementById("out");
  if (out) out.onclick = () => sb.auth.signOut();
  onSubmit("f-onb", async (fd) => {
    const id = await q(sb.rpc("create_company", { p_company_name: fd.get("company"), p_establishment_name: fd.get("est"), p_timezone: fd.get("tz") }));
    toast("Empresa cadastrada! Agora crie as funções da equipe.");
    await switchCompany(id, "funcoes");
  });
}

// ---------------------------------------------------------------- turnos (espelha shiftflow_scheduler.models.Shift)
const toMin = (t) => { const [h, m] = String(t).split(":").map(Number); return h * 60 + m; };
const hhmm = (t) => String(t).slice(0, 5);
const hm = (m) => `${Math.floor(m / 60)}h${m % 60 ? String(m % 60).padStart(2, "0") : ""}`;
function shiftInfo(sh) {
  const a = toMin(sh.start_time), span = (((toMin(sh.end_time) - a) % 1440) + 1440) % 1440;
  const work = span - sh.break_minutes;
  let night = 0;
  for (let k = 0; k < span; k++) { const t = (a + k) % 1440; if (t >= 1320 || t < 300) night++; }
  night = Math.min(night, work);
  return { span, work, night, eff: work + Math.round(night * (60 / 52.5 - 1)), cross: a + span > 1440, isNight: night >= 60 };
}
function shiftAbbr(shifts) {
  const out = {};
  shifts.forEach((sh) => {
    let ab = sh.name.trim().charAt(0).toUpperCase();
    if (Object.values(out).includes(ab)) ab = sh.name.trim().slice(0, 2).toUpperCase();
    out[sh.id] = ab;
  });
  return out;
}
async function getShifts(includeInactive = false) {
  let b = sb.from("shift_templates").select("id,code,abbr,remote,name,start_time,end_time,break_minutes,active").eq("establishment_id", S.est.id).order("start_time");
  if (!includeInactive) b = b.eq("active", true);
  return q(b);
}

// ---------------------------------------------------------------- dados comuns
const REGIMES = {
  "5x2": { label: "5x2", days: 5, help: "5 dias de trabalho e 2 folgas por semana." },
  "6x1": { label: "6x1", days: 6, help: "6 dias de trabalho e 1 folga. A partir de 16/12/2026 a lei exige 2 folgas por semana (EC 141/2026): só com convenção coletiva e compensação." },
  "12x36": { label: "12x36", days: null, help: "12h de trabalho e 36h de descanso, alternando dias. Exige acordo individual escrito, convenção ou acordo coletivo (CLT art. 59-A). Cadastre turnos de 12h." },
  "custom": { label: "Personalizado", days: null, help: "Os dias de trabalho por semana são definidos pessoa a pessoa (ex.: meio período)." },
};
const regimeDays = (pos, contract) => { const r = REGIMES[pos && pos.work_regime] || REGIMES.custom; return r.days ?? (pos && pos.work_regime === "12x36" ? null : contract.work_days_per_week); };
async function getPositions() {
  return q(sb.from("job_positions").select("id,code,name,work_regime,regime_basis").eq("tenant_id", S.tenant.id).order("name"));
}
async function getTeam() {
  const [emps, contracts] = await Promise.all([
    q(sb.from("employees").select("id,employee_code,full_name,active").eq("tenant_id", S.tenant.id).eq("active", true).order("full_name")),
    q(sb.from("employment_contracts").select("id,employee_id,job_position_id,start_date,end_date,daily_minutes,work_days_per_week,remote_days_min,remote_days_max").eq("establishment_id", S.est.id)),
  ]);
  const byEmp = {};
  contracts.forEach((c) => { if (!byEmp[c.employee_id] || c.start_date > byEmp[c.employee_id].start_date) byEmp[c.employee_id] = c; });
  return emps.filter((e) => byEmp[e.id]).map((e) => ({ ...e, contract: byEmp[e.id] }));
}

// ---------------------------------------------------------------- funções e cobertura
async function renderPositions() {
  const [pos, cov, allShifts] = await Promise.all([
    getPositions(),
    q(sb.from("coverage_requirements").select("id,job_position_id,min_staff,max_staff,weekdays,specific_date,shift_template_id").eq("establishment_id", S.est.id)),
    getShifts(true),
  ]);
  const shifts = allShifts.filter((x) => x.active);
  const grid = (p) => {
    const rows = cov.filter((c) => c.job_position_id === p.id && !c.specific_date && !c.shift_template_id);
    const sval = (sid, d) => { const r = cov.find((c) => c.job_position_id === p.id && c.shift_template_id === sid && c.weekdays.length === 1 && c.weekdays[0] === d); return r ? r.min_staff : 0; };
    const val = (d, k) => { const r = rows.find((c) => c.weekdays.length === 1 && c.weekdays[0] === d) || rows.find((c) => !c.weekdays.length); return r ? (r[k] ?? "") : ""; };
    return `<div class="panel stack" style="gap:16px">
      <div class="row" style="justify-content:space-between"><h3>${esc(p.name)} <span class="pill">${esc((REGIMES[p.work_regime] || REGIMES.custom).label)}</span></h3><button type="button" class="btn danger" data-del="${p.id}">Excluir função</button></div>
      <form class="form" data-reg="${p.id}">
        <div class="grid2">
          <label>Regime de trabalho<select name="regime">${Object.entries(REGIMES).map(([k, r]) => `<option value="${k}" ${p.work_regime === k ? "selected" : ""}>${r.label}</option>`).join("")}</select></label>
          <label>Fundamento (acordo, convenção ou cláusula)<input name="basis" maxlength="500" value="${esc(p.regime_basis || "")}" placeholder="Obrigatório no 12x36"></label>
        </div>
        <p class="small muted" data-reghelp>${esc((REGIMES[p.work_regime] || REGIMES.custom).help)}</p>
        <div class="row"><button class="btn" type="submit">Salvar regime</button><span class="err"></span></div>
      </form>
    <form class="form" data-pos="${p.id}">
      <div class="scroll"><table class="cov"><thead><tr><th></th>${WD.map((d) => `<th class="small muted">${d}</th>`).join("")}</tr></thead><tbody>
        <tr><td class="small"><b>Mínimo</b></td>${WD.map((_, d) => `<td><input type="number" min="0" max="99" name="min${d}" value="${esc(val(d, "min_staff") || 0)}" aria-label="Mínimo ${WDL[d]}"></td>`).join("")}</tr>
        <tr><td class="small"><b>Máximo</b></td>${WD.map((_, d) => `<td><input type="number" min="0" max="99" name="max${d}" value="${esc(val(d, "max_staff"))}" placeholder="–" aria-label="Máximo ${WDL[d]}"></td>`).join("")}</tr>
        ${shifts.map((sh) => `<tr><td class="small"><b>${esc(sh.abbr)}</b> ${esc(sh.name)}<br><span class="muted">${hhmm(sh.start_time)}–${hhmm(sh.end_time)}${sh.remote ? " · remoto" : ""}</span></td>${WD.map((_, d) => `<td><input type="number" min="0" max="99" name="s_${sh.id}_${d}" value="${esc(sval(sh.id, d))}" aria-label="Mínimo no turno ${esc(sh.name)} ${WDL[d]}"></td>`).join("")}</tr>`).join("")}
      </tbody></table></div>
      <p class="small muted">Mínimo e máximo valem para o dia todo e contam só quem está presencialmente na unidade${shifts.length ? "; as linhas de turno dizem quantas pessoas precisam estar em cada turno" : ""}. Máximo é opcional.</p>
      <div class="row"><button class="btn pri" type="submit">Salvar cobertura</button><span class="err"></span></div>
    </form></div>`;
  };
  shell("funcoes", `
  <section class="band"><div class="wrap stack">
    <h1>Funções, turnos e cobertura</h1>
    <p class="muted">Crie as funções (caixa, repositor, atendente…), os turnos da unidade e diga quantas pessoas você precisa em cada dia e turno.</p>
    <form id="f-pos" class="row"><label style="flex:1;min-width:220px">Nova função<input name="name" required placeholder="Ex.: Caixa"></label><button class="btn pri" type="submit" style="align-self:end">Adicionar</button><span class="err" style="align-self:end"></span></form>
  </div></section>
  <section class="sec"><div class="wrap stack">
    <h2>Turnos · ${esc(S.est.name)}</h2>
    <p class="muted small">Opcional. Sem turnos, o sistema monta só as folgas. Com turnos, ele escolhe o turno de cada dia respeitando 11h de descanso entre jornadas e conta a hora noturna reduzida (22h às 5h). Crie quantos precisar, com a sigla que quiser: M1 das 9h às 18h, M2 das 10h às 19h, um turno de 6h para estagiários ou jornada reduzida, HO para home office.</p>
    ${allShifts.length ? `<div class="scroll"><table class="list"><thead><tr><th>Sigla</th><th>Turno</th><th>Horário</th><th>Intervalo</th><th>Conta como</th><th></th></tr></thead><tbody>
      ${allShifts.map((sh) => { const i = shiftInfo(sh); return `<tr><td data-l="Sigla"><span class="c ${sh.remote ? "R" : i.isNight ? "N" : ""}" style="width:auto;min-width:36px;padding:0 6px;display:inline-grid">${esc(sh.abbr)}</span></td><td data-l="Turno"><b>${esc(sh.name)}</b> ${sh.remote ? `<span class="pill">remoto</span>` : ""} ${i.isNight ? `<span class="pill">noturno</span>` : ""} ${sh.active ? "" : `<span class="pill">desativado</span>`}</td>
        <td data-l="Horário" class="num">${hhmm(sh.start_time)} às ${hhmm(sh.end_time)}${i.cross ? " (dia seguinte)" : ""}</td>
        <td data-l="Intervalo" class="num">${sh.break_minutes} min</td>
        <td data-l="Conta como" class="num">${hm(i.eff)}${i.night ? ` <span class="small muted">(${hm(i.work)} de relógio)</span>` : ""}</td>
        <td><button class="btn ghost" data-sedit="${sh.id}">Editar</button> <button class="btn ghost" data-sact="${sh.id}" data-on="${sh.active ? "0" : "1"}">${sh.active ? "Desativar" : "Ativar"}</button> <button class="btn ghost" data-sdel="${sh.id}">Excluir</button></td></tr>`; }).join("")}
    </tbody></table></div>` : `<div class="empty">Nenhum turno cadastrado.</div>`}
    <form id="f-shift" class="panel form">
      <h3 id="shtitle">Novo turno</h3>
      <input type="hidden" name="id" value="">
      <div class="grid2">
        <label>Sigla na escala<input name="abbr" required maxlength="4" placeholder="Ex.: M1" style="text-transform:uppercase"></label>
        <label>Nome<input name="name" required maxlength="40" placeholder="Ex.: Manhã 9h às 18h"></label>
        <label>Entrada<input name="start" type="time" required value="06:00"></label>
        <label>Saída<input name="end" type="time" required value="14:20"></label>
        <label>Intervalo (minutos)<input name="brk" type="number" min="0" max="240" value="60" required></label>
      </div>
      <label style="display:flex;gap:8px;align-items:center;font-weight:500"><input type="checkbox" name="remote" style="min-height:auto"> Trabalho remoto (home office): não conta na cobertura presencial da loja</label>
      <p class="small" id="shint"></p>
      <div class="row"><button class="btn pri" type="submit" id="shsave">Adicionar turno</button><button class="btn ghost" type="button" id="shcancel" hidden>Cancelar edição</button><span class="err"></span></div>
    </form>
  </div></section>
  <section class="sec"><div class="wrap stack">
    ${pos.length ? pos.map(grid).join("") : `<div class="empty">Nenhuma função ainda. Comece adicionando a primeira acima.</div>`}
    ${pos.length ? `<a class="btn teal" href="#equipe" style="justify-self:start">Próximo: cadastrar a equipe</a>` : ""}
  </div></section>`);

  onSubmit("f-pos", async (fd) => {
    const name = fd.get("name").trim();
    await q(sb.from("job_positions").insert({ tenant_id: S.tenant.id, name, code: slug(name) }));
    toast("Função criada."); renderPositions();
  });
  const fs = document.getElementById("f-shift");
  const shHint = () => {
    const fd = new FormData(fs);
    if (!fd.get("start") || !fd.get("end") || fd.get("start") === fd.get("end")) { document.getElementById("shint").textContent = ""; return; }
    const i = shiftInfo({ start_time: fd.get("start"), end_time: fd.get("end"), break_minutes: +fd.get("brk") || 0 });
    document.getElementById("shint").textContent = `${hm(i.work)} de trabalho${i.cross ? ", termina no dia seguinte" : ""}${i.night ? `; ${hm(i.night)} noturnas contam como ${hm(i.eff)} no total (hora noturna reduzida)` : ""}.`;
  };
  fs.addEventListener("input", shHint); shHint();
  onSubmit("f-shift", async (fd) => {
    const id = fd.get("id"), name = fd.get("name").trim(), start = fd.get("start"), end = fd.get("end"), brk = +fd.get("brk");
    const abbr = fd.get("abbr").trim().toUpperCase();
    if (!/^[A-Z0-9+-]{1,4}$/.test(abbr)) throw new Error("A sigla deve ter de 1 a 4 letras ou números, sem acento (ex.: M1, HO).");
    if (allShifts.some((x) => x.abbr === abbr && x.id !== id)) throw new Error(`Já existe um turno com a sigla ${abbr}.`);
    if (start === end) throw new Error("Entrada e saída não podem ser iguais.");
    const i = shiftInfo({ start_time: start, end_time: end, break_minutes: brk });
    if (brk >= i.span) throw new Error("O intervalo é maior que o turno.");
    const row = { name, abbr, start_time: start, end_time: end, break_minutes: brk, remote: !!fd.get("remote") };
    if (id) {
      await q(sb.from("shift_templates").update(row).eq("id", id));
      toast("Turno atualizado. Vale para as próximas escalas geradas; as já publicadas não mudam.");
    } else {
      let code = slug(name).slice(0, 40);
      if (allShifts.some((x) => x.code === code)) code = (code.slice(0, 34) + "-" + Date.now().toString(36).slice(-5));
      await q(sb.from("shift_templates").insert({ tenant_id: S.tenant.id, establishment_id: S.est.id, code, ...row }));
      toast("Turno criado. Agora diga quantas pessoas precisa nele, na cobertura de cada função.");
    }
    renderPositions();
  });
  $app.querySelectorAll("[data-sedit]").forEach((b) => (b.onclick = () => {
    const sh = allShifts.find((x) => x.id === b.dataset.sedit), el = fs.elements;
    el.id.value = sh.id; el.abbr.value = sh.abbr; el.name.value = sh.name; el.start.value = hhmm(sh.start_time);
    el.end.value = hhmm(sh.end_time); el.brk.value = sh.break_minutes; el.remote.checked = !!sh.remote;
    document.getElementById("shtitle").textContent = `Editar turno ${sh.abbr}`;
    document.getElementById("shsave").textContent = "Salvar alterações";
    document.getElementById("shcancel").hidden = false;
    shHint();
    if (fs.scrollIntoView) fs.scrollIntoView({ behavior: "smooth", block: "center" });
  }));
  document.getElementById("shcancel").onclick = () => renderPositions();
  $app.querySelectorAll("[data-sact]").forEach((b) => (b.onclick = async () => {
    try { await q(sb.from("shift_templates").update({ active: b.dataset.on === "1" }).eq("id", b.dataset.sact)); renderPositions(); }
    catch (e) { toast(errMsg(e), true); }
  }));
  $app.querySelectorAll("[data-sdel]").forEach((b) => (b.onclick = async () => {
    if (!confirm("Excluir este turno? Se ele já foi usado em alguma escala, desative em vez de excluir.")) return;
    try { await q(sb.from("shift_templates").delete().eq("id", b.dataset.sdel)); toast("Turno excluído."); renderPositions(); }
    catch (e) { toast(/foreign key/.test(e.message || "") ? "Este turno já foi usado em escalas: use “Desativar”." : errMsg(e), true); }
  }));
  $app.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => {
    if (!confirm("Excluir esta função e a cobertura dela?")) return;
    try {
      await q(sb.from("coverage_requirements").delete().eq("job_position_id", b.dataset.del).eq("establishment_id", S.est.id));
      await q(sb.from("job_positions").delete().eq("id", b.dataset.del));
      toast("Função excluída."); renderPositions();
    } catch (e) { toast(errMsg(e), true); }
  }));
  $app.querySelectorAll("form[data-reg]").forEach((f) => {
    f.elements.regime.onchange = () => { f.querySelector("[data-reghelp]").textContent = REGIMES[f.elements.regime.value].help; };
    f.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const out = f.querySelector(".err"), btn = f.querySelector("[type=submit]");
      out.textContent = "";
      const regime = f.elements.regime.value, basis = f.elements.basis.value.trim();
      if (regime === "12x36" && basis.length < 10) { out.textContent = "No 12x36, informe o fundamento: acordo individual escrito, convenção ou acordo coletivo (CLT art. 59-A)."; return; }
      busy(btn, true);
      try {
        await q(sb.from("job_positions").update({ work_regime: regime, regime_basis: basis || null }).eq("id", f.dataset.reg));
        toast(regime === "6x1" ? "Regime salvo. Atenção: a partir de 16/12/2026 a lei exige 2 folgas por semana." : "Regime salvo.");
        renderPositions();
      } catch (e) { out.textContent = errMsg(e); busy(btn, false); }
    });
  });
  $app.querySelectorAll("form[data-pos]").forEach((f) => f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const pid = f.dataset.pos, fd = new FormData(f), btn = f.querySelector("[type=submit]"), out = f.querySelector(".err");
    out.textContent = "";
    const rows = [];
    for (let d = 0; d < 7; d++) {
      const mn = parseInt(fd.get("min" + d) || "0", 10), mxRaw = fd.get("max" + d), mx = mxRaw === "" ? null : parseInt(mxRaw, 10);
      if (mx !== null && mx < mn) { out.textContent = `${WDL[d]}: o máximo não pode ser menor que o mínimo.`; return; }
      if (mn > 0 || mx !== null) rows.push({ tenant_id: S.tenant.id, establishment_id: S.est.id, job_position_id: pid, min_staff: mn, max_staff: mx, weekdays: [d] });
      for (const sh of shifts) {
        const v = parseInt(fd.get(`s_${sh.id}_${d}`) || "0", 10);
        if (v > 0) rows.push({ tenant_id: S.tenant.id, establishment_id: S.est.id, job_position_id: pid, min_staff: v, max_staff: null, weekdays: [d], shift_template_id: sh.id });
      }
    }
    busy(btn, true);
    try {
      await q(sb.from("coverage_requirements").delete().eq("job_position_id", pid).eq("establishment_id", S.est.id).is("specific_date", null));
      if (rows.length) await q(sb.from("coverage_requirements").insert(rows));
      toast("Cobertura salva.");
    } catch (e) { out.textContent = errMsg(e); }
    finally { busy(btn, false); }
  }));
}

// ---------------------------------------------------------------- equipe
async function renderTeam() {
  const [pos, team, abs, prefs, shifts, allowedRows, restRules] = await Promise.all([
    getPositions(), getTeam(),
    q(sb.from("employee_absences").select("id,employee_id,type,start_date,end_date").eq("tenant_id", S.tenant.id).gte("end_date", addDays(today(), -60)).order("start_date")),
    q(sb.from("employee_preferences").select("employee_id,rest_weekdays").eq("tenant_id", S.tenant.id)),
    getShifts(),
    q(sb.from("employee_allowed_shifts").select("employee_id,shift_template_id").eq("tenant_id", S.tenant.id)),
    q(sb.from("rest_day_rules").select("id,kind,weekdays,employee_id").eq("establishment_id", S.est.id).not("employee_id", "is", null)),
  ]);
  const posById = Object.fromEntries(pos.map((p) => [p.id, p]));
  const restOf = (id, kind) => restRules.filter((r) => r.employee_id === id && r.kind === kind).flatMap((r) => r.weekdays);
  const daysTxt = (arr) => [...new Set(arr)].sort().map((d) => WD[d]).join(", ");
  const restLabel = (id) => {
    const parts = [];
    const fx = restOf(id, "FIXED_REST"), no = restOf(id, "NO_REST"), pf = prefOf[id] || [];
    if (fx.length) parts.push(`<span class="pill ok">fixa: ${daysTxt(fx)}</span>`);
    if (pf.length) parts.push(`<span class="pill">prefere: ${daysTxt(pf)}</span>`);
    if (no.length) parts.push(`<span class="pill bad">não folga: ${daysTxt(no)}</span>`);
    return parts.join(" ") || "–";
  };
  const posName = Object.fromEntries(pos.map((p) => [p.id, p.name]));
  const shiftName = Object.fromEntries(shifts.map((x) => [x.id, x.name]));
  const allowedOf = {};
  allowedRows.forEach((r) => { if (shiftName[r.shift_template_id]) (allowedOf[r.employee_id] ||= []).push(r.shift_template_id); });
  const shiftLabel = (id) => { const a = allowedOf[id] || []; return !shifts.length ? "" : a.length === 1 ? `Fixo: ${esc(shiftName[a[0]])}` : a.length ? `Rodízio: ${a.map((x) => esc(shiftName[x])).join(", ")}` : "Qualquer turno"; };
  const hasRemote = shifts.some((x) => x.remote);
  const remoteLabel = (c) => (c.remote_days_min == null && c.remote_days_max == null ? "" :
    `<br><span class="small muted">remoto: ${c.remote_days_min ?? 0} a ${c.remote_days_max ?? 7} dia(s)/semana</span>`);
  const remoteFields = (minV = "", maxV = "") => `<div class="grid2">
    <label>Dias remotos por semana: mínimo<input name="rmin" type="number" min="0" max="7" value="${minV}" placeholder="sem mínimo"></label>
    <label>Dias remotos por semana: máximo<input name="rmax" type="number" min="0" max="7" value="${maxV}" placeholder="sem máximo"></label></div>`;
  const shiftChecks = (name) => `<div class="chk">${shifts.map((x) => `<label><input type="checkbox" name="${name}" value="${x.id}">${esc(x.name)}</label>`).join("")}</div>`;
  const prefOf = Object.fromEntries(prefs.map((p) => [p.employee_id, p.rest_weekdays]));
  const ABS = { VACATION: "Férias", SICK_LEAVE: "Afastamento médico", UNPAID_LEAVE: "Licença não remunerada", OTHER_ABSENCE: "Outra ausência" };
  const posOpts = pos.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("");
  const empOpts = team.map((e) => `<option value="${e.id}">${esc(e.full_name)}</option>`).join("");
  const wdChecks = (name) => `<div class="chk">${WD.map((d, i) => `<label><input type="checkbox" name="${name}" value="${i}">${d}</label>`).join("")}</div>`;

  shell("equipe", `
  <section class="band"><div class="wrap stack">
    <div class="row" style="justify-content:space-between"><h1>Equipe · ${esc(S.est.name)}</h1><span class="pill">${team.length} pessoa(s)</span></div>
    ${!pos.length ? `<div class="panel">Crie as funções primeiro em <a href="#funcoes">Funções e cobertura</a>.</div>` : `
    <form id="f-emp" class="panel form">
      <h3>Adicionar pessoa</h3>
      <div class="grid2">
        <label>Nome<input name="name" required></label>
        <label>Função<select name="pos" required>${posOpts}</select></label>
        <label>Horas por dia<input name="hours" type="number" min="1" max="12" step="0.25" value="8" required></label>
        <label>Dias de trabalho por semana<input name="days" type="number" min="1" max="7" value="5" required><span class="small muted" style="font-weight:400" data-daysnote></span></label>
        <label>Data de admissão<input name="start" type="date" value="${today()}" required></label>
        <label>Matrícula (opcional)<input name="code" placeholder="gerada se vazia"></label>
      </div>
      <label>Folga fixa (obrigatória, opcional)${wdChecks("fix")}</label>
      <label>Prefere folgar em (desejo, opcional)${wdChecks("pref")}</label>
      ${shifts.length ? `<label>Turnos que pode fazer${shiftChecks("sh")}<span class="small muted" style="font-weight:400">Marque 1 para turno fixo, vários para rodízio, nenhum para qualquer turno. Turnos maiores que as horas por dia do contrato nunca são usados para a pessoa.</span></label>` : ""}
      ${hasRemote ? remoteFields() : ""}
      <div class="row"><button class="btn pri" type="submit">Adicionar</button><span class="err"></span></div>
    </form>`}
  </div></section>
  <section class="sec"><div class="wrap stack">
    ${team.length ? `<div class="scroll"><table class="list"><thead><tr><th>Nome</th><th>Função</th><th>Jornada</th><th>Admissão</th>${shifts.length ? "<th>Turno</th>" : ""}<th>Folgas</th><th>Ausências</th><th></th></tr></thead><tbody>
      ${team.map((e) => {
        const a = abs.filter((x) => x.employee_id === e.id);
        return `<tr><td data-l="Nome"><b>${esc(e.full_name)}</b><br><span class="small muted">${esc(e.employee_code)}</span></td>
          <td data-l="Função">${esc(posName[e.contract.job_position_id] || "")}</td>
          <td data-l="Jornada" class="num">${(e.contract.daily_minutes / 60).toLocaleString("pt-BR")}h · ${esc(posById[e.contract.job_position_id] && posById[e.contract.job_position_id].work_regime !== "custom" ? REGIMES[posById[e.contract.job_position_id].work_regime].label : `${e.contract.work_days_per_week} dias/sem`)}${remoteLabel(e.contract)}</td>
          <td data-l="Admissão" class="num">${br(e.contract.start_date)}</td>
          ${shifts.length ? `<td data-l="Turno">${shiftLabel(e.id)}</td>` : ""}
          <td data-l="Folgas">${restLabel(e.id)}</td>
          <td data-l="Ausências">${a.map((x) => `<span class="pill">${ABS[x.type]} ${br(x.start_date)}–${br(x.end_date)} <button class="btn ghost" style="min-height:28px;padding:0 6px" data-delabs="${x.id}" aria-label="Remover ausência">×</button></span>`).join(" ") || "–"}</td>
          <td><button class="btn danger" data-off="${e.id}">Desligar</button></td></tr>`;
      }).join("")}</tbody></table></div>` : `<div class="empty">Ninguém cadastrado ainda.</div>`}
    ${team.length ? `
    <div class="grid2" style="grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr))">
      <form id="f-abs" class="panel form"><h3>Registrar férias ou ausência</h3>
        <label>Pessoa<select name="emp">${empOpts}</select></label>
        <label>Tipo<select name="type">${Object.entries(ABS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>
        <div class="grid2"><label>Início<input name="s" type="date" required></label><label>Fim<input name="e" type="date" required></label></div>
        <div class="row"><button class="btn pri" type="submit">Registrar</button><span class="err"></span></div>
      </form>
      <form id="f-rest" class="panel form"><h3>Folgas da pessoa</h3>
        <label>Pessoa<select name="emp">${empOpts}</select></label>
        <label>Folga fixa: obrigatória, sempre nesses dias${wdChecks("fix")}</label>
        <label>Não pode folgar: obrigatório trabalhar nesses dias${wdChecks("no")}</label>
        <label>Prefere folgar: desejo, atendido quando possível${wdChecks("pref")}</label>
        <p class="small muted">Na escala, folga fixa aparece como <b>FF</b>, preferência atendida como <b>FP</b> e folga comum como <b>F</b>.</p>
        <div class="row"><button class="btn pri" type="submit">Salvar</button><span class="err"></span></div>
      </form>
      <form id="f-job" class="panel form"><h3>Jornada e trabalho híbrido</h3>
        <label>Pessoa<select name="emp" id="job-emp">${empOpts}</select></label>
        <div class="grid2">
          <label>Horas por dia<input name="hours" type="number" min="1" max="12" step="0.25" required></label>
          <label>Dias de trabalho por semana<input name="days" type="number" min="1" max="7" required><span class="small muted" style="font-weight:400" data-daysnote></span></label>
        </div>
        ${hasRemote ? remoteFields() : `<p class="small muted">Para trabalho híbrido, crie um turno marcado como remoto em Funções e turnos.</p>`}
        <p class="small muted">Jornada reduzida (ex.: mães, acordos) ou estágio: diminua as horas por dia aqui. Para limitar também as horas por semana, crie uma regra para a pessoa em Regras.</p>
        <div class="row"><button class="btn pri" type="submit">Salvar</button><span class="err"></span></div>
      </form>
      ${shifts.length ? `<form id="f-esh" class="panel form"><h3>Turnos da pessoa</h3>
        <label>Pessoa<select name="emp">${empOpts}</select></label>
        <label>Pode fazer${shiftChecks("sh")}</label>
        <p class="small muted">1 turno = fixo. Vários = o sistema faz o rodízio entre eles. Nenhum = qualquer turno.</p>
        <div class="row"><button class="btn pri" type="submit">Salvar</button><span class="err"></span></div>
      </form>` : ""}
    </div>
    <form id="f-csv" class="panel form"><h3>Importar planilha (CSV)</h3>
      <p class="small muted">Use uma linha por pessoa, com as colunas nesta ordem:</p>
      <ol class="small" style="margin:0;padding-left:20px">
        <li><b>nome</b></li><li><b>função</b>: igual ao nome cadastrado em Funções e turnos</li>
        <li><b>horas por dia</b>: ex. 8 ou 6</li><li><b>dias por semana</b>: só usado no regime personalizado</li>
        <li><b>admissão</b>: dd/mm/aaaa</li>
      </ol>
      <p class="small muted">Separe as colunas com ponto e vírgula (;) ou vírgula (,). A primeira linha pode ser o cabeçalho.</p>
      <div class="row"><button type="button" class="btn ghost" id="csv-model">Baixar planilha modelo</button></div>
      <input type="file" name="file" accept=".csv,text/csv" required>
      <div class="row"><button class="btn pri" type="submit">Importar</button><span class="err"></span></div>
      <div id="csv-out"></div>
    </form>
    <a class="btn teal" href="#escalas" style="justify-self:start">Próximo: gerar a escala</a>` : ""}
  </div></section>`);

  const addEmployee = async ({ name, posId, hours, days, start, code }) => {
    const emp = await q(sb.from("employees").insert({ tenant_id: S.tenant.id, full_name: name, employee_code: code || "F" + Date.now().toString(36).toUpperCase() + Math.floor(Math.random() * 90 + 10) }).select("id").single());
    try {
      await q(sb.from("employment_contracts").insert({ tenant_id: S.tenant.id, employee_id: emp.id, establishment_id: S.est.id, job_position_id: posId, start_date: start, daily_minutes: Math.round(hours * 60), work_days_per_week: days }));
    } catch (e) { await sb.from("employees").delete().eq("id", emp.id); throw e; }
    return emp.id;
  };
  const saveRest = async (empId, fix, no) => {
    const both = fix.filter((d) => no.includes(d));
    if (both.length) throw new Error(`${WDL[both[0]]} está como folga fixa e como "não pode folgar" ao mesmo tempo.`);
    await q(sb.from("rest_day_rules").delete().eq("employee_id", empId).eq("establishment_id", S.est.id));
    const rows = [];
    if (fix.length) rows.push({ tenant_id: S.tenant.id, establishment_id: S.est.id, kind: "FIXED_REST", weekdays: fix, employee_id: empId, created_by: S.session.user.id });
    if (no.length) rows.push({ tenant_id: S.tenant.id, establishment_id: S.est.id, kind: "NO_REST", weekdays: no, employee_id: empId, created_by: S.session.user.id });
    if (rows.length) await q(sb.from("rest_day_rules").insert(rows));
  };
  const savePref = async (empId, wds) => {
    if (!wds.length) { await q(sb.from("employee_preferences").delete().eq("employee_id", empId)); return; }
    await q(sb.from("employee_preferences").upsert({ tenant_id: S.tenant.id, employee_id: empId, rest_weekdays: wds, updated_at: new Date().toISOString() }));
  };

  const saveShifts = async (empId, ids) => {
    await q(sb.from("employee_allowed_shifts").delete().eq("employee_id", empId));
    if (ids.length) await q(sb.from("employee_allowed_shifts").insert(ids.map((sid) => ({ tenant_id: S.tenant.id, employee_id: empId, shift_template_id: sid }))));
  };
  const readRemote = (fd) => {
    const mn = fd.get("rmin"), mx = fd.get("rmax");
    const rmin = mn === null || mn === "" ? null : +mn, rmax = mx === null || mx === "" ? null : +mx;
    if (rmin !== null && rmax !== null && rmin > rmax) throw new Error("O mínimo de dias remotos não pode ser maior que o máximo.");
    return { remote_days_min: rmin, remote_days_max: rmax };
  };
  const jobForm = document.getElementById("f-job");
  const fillJob = () => {
    const e = team.find((x) => x.id === jobForm.elements.emp.value);
    if (!e) return;
    jobForm.elements.hours.value = e.contract.daily_minutes / 60;
    jobForm.elements.days.value = e.contract.work_days_per_week;
    if (jobForm.elements.rmin) { jobForm.elements.rmin.value = e.contract.remote_days_min ?? ""; jobForm.elements.rmax.value = e.contract.remote_days_max ?? ""; }
  };
  if (jobForm) { jobForm.elements.emp.onchange = fillJob; fillJob(); }
  onSubmit("f-job", async (fd) => {
    const e = team.find((x) => x.id === fd.get("emp"));
    const upd = { daily_minutes: Math.round(+fd.get("hours") * 60), work_days_per_week: +(fd.get("days") || jobForm.elements.days.value || 5) };
    if (jobForm.elements.rmin) Object.assign(upd, readRemote(fd));
    await q(sb.from("employment_contracts").update(upd).eq("id", e.contract.id));
    toast("Jornada atualizada. Vale para as próximas escalas geradas."); renderTeam();
  });
  onSubmit("f-esh", async (fd) => { await saveShifts(fd.get("emp"), fd.getAll("sh")); toast("Turnos salvos."); renderTeam(); });
  onSubmit("f-emp", async (fd) => {
    const id = await addEmployee({ name: fd.get("name").trim(), posId: fd.get("pos"), hours: +fd.get("hours"), days: +(fd.get("days") || empForm.elements.days.value || 5), start: fd.get("start"), code: fd.get("code").trim() });
    const wds = fd.getAll("pref").map(Number);
    if (wds.length) await savePref(id, wds);
    const fx = fd.getAll("fix").map(Number);
    if (fx.length) await saveRest(id, fx, []);
    const shs = fd.getAll("sh");
    if (shs.length) await saveShifts(id, shs);
    if (hasRemote) {
      const rr = readRemote(fd);
      if (rr.remote_days_min !== null || rr.remote_days_max !== null)
        await q(sb.from("employment_contracts").update(rr).eq("employee_id", id).eq("establishment_id", S.est.id));
    }
    toast("Pessoa adicionada."); renderTeam();
  });
  onSubmit("f-abs", async (fd) => {
    if (fd.get("e") < fd.get("s")) throw new Error("O fim não pode ser antes do início.");
    await q(sb.from("employee_absences").insert({ tenant_id: S.tenant.id, employee_id: fd.get("emp"), type: fd.get("type"), start_date: fd.get("s"), end_date: fd.get("e") }));
    toast("Ausência registrada."); renderTeam();
  });
  const restForm = document.getElementById("f-rest");
  const fillRest = () => {
    const id = restForm.elements.emp.value;
    const sets = { fix: restOf(id, "FIXED_REST"), no: restOf(id, "NO_REST"), pref: prefOf[id] || [] };
    restForm.querySelectorAll("input[type=checkbox]").forEach((c) => { c.checked = (sets[c.name] || []).includes(+c.value); });
  };
  if (restForm) { restForm.elements.emp.onchange = fillRest; fillRest(); }
  onSubmit("f-rest", async (fd) => {
    const emp = fd.get("emp");
    await saveRest(emp, fd.getAll("fix").map(Number), fd.getAll("no").map(Number));
    await savePref(emp, fd.getAll("pref").map(Number));
    toast("Folgas salvas."); renderTeam();
  });
  // dias por semana só valem no regime personalizado
  const syncDays = (form, posId) => {
    if (!form) return;
    const p = posById[posId], r = REGIMES[(p && p.work_regime) || "custom"];
    const inp = form.elements.days, note = form.querySelector("[data-daysnote]");
    if (p && p.work_regime !== "custom") {
      if (r.days) inp.value = r.days;
      inp.disabled = true;
      note.textContent = `Definido pelo regime ${r.label} da função.`;
    } else { inp.disabled = false; note.textContent = ""; }
  };
  const empForm = document.getElementById("f-emp");
  if (empForm) { empForm.elements.pos.onchange = () => syncDays(empForm, empForm.elements.pos.value); syncDays(empForm, empForm.elements.pos.value); }
  if (jobForm) {
    const prevFill = jobForm.elements.emp.onchange;
    jobForm.elements.emp.onchange = () => { prevFill(); const e = team.find((x) => x.id === jobForm.elements.emp.value); syncDays(jobForm, e && e.contract.job_position_id); };
    jobForm.elements.emp.onchange();
  }
  const model = document.getElementById("csv-model");
  if (model) model.onclick = () => {
    const ex = pos[0] ? pos[0].name : "Caixa";
    const csv = "\uFEFFnome;função;horas por dia;dias por semana;admissão\n" + `Maria Silva;${ex};8;5;01/12/2026\nJoão Souza;${ex};6;5;15/11/2026\n`;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    a.download = "modelo-equipe-shiftflow.csv";
    document.body.appendChild(a); a.click(); a.remove();
  };
  onSubmit("f-csv", async (fd) => {
    const text = await fd.get("file").text();
    const byName = Object.fromEntries(pos.map((p) => [p.name.trim().toLowerCase(), p.id]));
    const lines = text.replace(/^﻿/, "").split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    let ok = 0; const errs = [];
    for (let i = 0; i < lines.length; i++) {
      const c = lines[i].split(/[;,]/).map((x) => x.trim().replace(/^"|"$/g, ""));
      if (i === 0 && /nome/i.test(c[0])) continue;
      const [name, posN, h, d, adm] = c;
      const posId = byName[(posN || "").toLowerCase()];
      const m = (adm || "").match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
      if (!name || !posId) { errs.push(`Linha ${i + 1}: ${!name ? "sem nome" : `função “${posN}” não existe`}`); continue; }
      try {
        await addEmployee({ name, posId, hours: parseFloat((h || "8").replace(",", ".")) || 8, days: parseInt(d || "5", 10) || 5, start: m ? `${m[3]}-${pad(m[2])}-${pad(m[1])}` : today() });
        ok++;
      } catch (e) { errs.push(`Linha ${i + 1}: ${errMsg(e)}`); }
    }
    document.getElementById("csv-out").innerHTML = `<p><b>${ok}</b> pessoa(s) importada(s).</p>${errs.length ? `<ul class="small">${errs.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}`;
    if (ok) toast(`${ok} pessoa(s) importada(s).`);
  });
  $app.querySelectorAll("[data-off]").forEach((b) => (b.onclick = async () => {
    if (!confirm("Desligar esta pessoa? Ela deixa de entrar nas próximas escalas.")) return;
    try { await q(sb.from("employees").update({ active: false }).eq("id", b.dataset.off)); toast("Pessoa desligada."); renderTeam(); }
    catch (e) { toast(errMsg(e), true); }
  }));
  $app.querySelectorAll("[data-delabs]").forEach((b) => (b.onclick = async () => {
    try { await q(sb.from("employee_absences").delete().eq("id", b.dataset.delabs)); renderTeam(); } catch (e) { toast(errMsg(e), true); }
  }));
}

// ---------------------------------------------------------------- períodos
async function renderPeriods() {
  const [periods, pos, team, cov] = await Promise.all([
    q(sb.from("schedule_periods").select("id,start_date,end_date,status,created_at").eq("establishment_id", S.est.id).neq("status", "ARCHIVED").order("start_date", { ascending: false })),
    getPositions(), getTeam(),
    q(sb.from("coverage_requirements").select("id").eq("establishment_id", S.est.id).limit(1)),
  ]);
  const steps = [[pos.length > 0, "Criar as funções", "#funcoes"], [cov.length > 0, "Definir a cobertura por dia", "#funcoes"], [team.length > 0, "Cadastrar a equipe", "#equipe"], [periods.length > 0, "Criar o primeiro período e gerar a escala", "#escalas"]];
  const ready = steps.slice(0, 3).every((s) => s[0]);
  const ST = { DRAFT: ["Rascunho", "wait"], PUBLISHED: ["Publicada", "ok"] };
  shell("escalas", `
  <section class="band"><div class="wrap stack">
    <h1>Escalas de folgas</h1>
    ${steps.some((s) => !s[0]) ? `<div class="panel"><h3>Primeiros passos</h3><ol>${steps.map(([done, l, h]) => `<li>${done ? "✓ " : ""}<a href="${h}">${l}</a></li>`).join("")}</ol></div>` : ""}
    <form id="f-per" class="panel form">
      <h3>Novo período</h3>
      <div class="grid2">
        <label>Começa em<input type="date" name="start" value="${nextMonday()}" required></label>
        <label>Duração<select name="weeks"><option value="1">1 semana</option><option value="2">2 semanas</option><option value="4" selected>4 semanas</option><option value="5">5 semanas</option></select></label>
      </div>
      <div class="row"><button class="btn pri" type="submit" ${ready ? "" : "disabled"}>Criar período</button><span class="err"></span></div>
      ${ready ? "" : `<p class="small muted">Complete os primeiros passos para criar um período.</p>`}
    </form>
  </div></section>
  <section class="sec"><div class="wrap">
    ${periods.length ? `<table class="list"><thead><tr><th>Período</th><th>Situação</th><th></th></tr></thead><tbody>
      ${periods.map((p) => `<tr><td data-l="Período"><b>${br(p.start_date)} a ${br(p.end_date)}</b></td><td data-l="Situação"><span class="pill ${ST[p.status][1]}">${ST[p.status][0]}</span></td><td><a class="btn" href="#periodo/${p.id}">Abrir</a></td></tr>`).join("")}
    </tbody></table>` : `<div class="empty">Nenhum período ainda.</div>`}
  </div></section>`);
  onSubmit("f-per", async (fd) => {
    const start = fd.get("start"), end = addDays(start, 7 * +fd.get("weeks") - 1);
    const p = await q(sb.from("schedule_periods").insert({ tenant_id: S.tenant.id, establishment_id: S.est.id, start_date: start, end_date: end, created_by: S.session.user.id }).select("id").single());
    location.hash = "periodo/" + p.id;
  });
}

async function renderPeriod(id) {
  const per = await q(sb.from("schedule_periods").select("id,start_date,end_date,status").eq("id", id).single());
  const gens = await q(sb.from("schedule_generations").select("id,number,status,solver_status,publishable,approved_at,error_message,created_at,finished_at,stats").eq("period_id", id).order("number", { ascending: false }));
  const pubs = await q(sb.from("schedule_publications").select("generation_id,version,published_at").eq("period_id", id).order("version", { ascending: false }));
  const g = gens[0];
  const pubOf = Object.fromEntries(pubs.map((p) => [p.generation_id, p]));
  const running = g && (g.status === "QUEUED" || g.status === "RUNNING");

  let body = "";
  if (!g) body = `<div class="empty">Ainda não há escala para este período. Clique em <b>Gerar escala</b>.</div>`;
  else if (running) body = `<div class="panel wait-box"><div class="spin" aria-hidden="true"></div><div><b>Gerando a escala…</b><br><span class="small muted">${C.workerUrl ? "Na primeira vez do dia o servidor pode levar cerca de 1 minuto para acordar." : "O motor ainda não está conectado: o pedido fica na fila e será processado assim que ele estiver no ar."}</span></div></div>`;
  else if (g.status === "FAILED") body = `<div class="panel"><p class="err">A geração falhou.</p><p class="small muted">${esc(g.error_message || "")}</p></div>`;
  else body = await scheduleView(per, g);

  const canApprove = g && g.status === "DONE" && g.publishable && !g.approved_at;
  const canPublish = g && g.approved_at && !pubOf[g.id];
  shell("escalas", `
  <section class="band"><div class="wrap stack">
    <a href="#escalas" class="small">← Escalas</a>
    <div class="row" style="justify-content:space-between;align-items:end">
      <div><h1>${br(per.start_date)} a ${br(per.end_date)}</h1>
      <p class="muted" style="margin:6px 0 0">${g ? `Versão gerada nº ${g.number}` : "Sem escala gerada"}${pubs[0] ? ` · publicada v${pubs[0].version} em ${new Date(pubs[0].published_at).toLocaleString("pt-BR")}` : ""}</p></div>
      <div class="row">
        <button class="btn ${g ? "" : "pri"}" id="gen" ${running ? "disabled" : ""}>${g ? "Gerar nova versão" : "Gerar escala"}</button>
        <button class="btn pri" id="approve" ${canApprove ? "" : "disabled"}>${g && g.approved_at ? "Aprovada" : "Aprovar"}</button>
        <button class="btn teal" id="publish" ${canPublish ? "" : "disabled"}>${g && pubOf[g.id] ? "Publicada" : "Publicar"}</button>
      </div>
    </div>
  </div></section>
  <section class="sec"><div class="wrap stack">${body}
    ${gens.length > 1 ? `<details><summary>Versões anteriores (${gens.length - 1})</summary><ul>${gens.slice(1).map((x) => `<li>nº ${x.number} · ${x.status === "DONE" ? (x.publishable ? "sem erros" : "com erros") : x.status} · ${new Date(x.created_at).toLocaleString("pt-BR")}${pubOf[x.id] ? ` · publicada v${pubOf[x.id].version}` : ""}</li>`).join("")}</ul></details>` : ""}
    ${per.status === "DRAFT" ? `<button class="btn danger" id="arch" style="justify-self:start">Arquivar período</button>` : ""}
  </div></section>`);

  const act = (btnId, fn) => { const b = document.getElementById(btnId); if (b) b.onclick = async () => { busy(b, true); try { await fn(); } catch (e) { toast(errMsg(e), true); busy(b, false); } }; };
  if (document.getElementById("tools")) wireScheduleTools(id, g, running);
  act("gen", async () => { await q(sb.rpc("request_generation", { p_period_id: id })); kickWorker(); renderPeriod(id); });
  act("approve", async () => { await q(sb.rpc("approve_generation", { p_generation_id: g.id })); toast("Escala aprovada."); renderPeriod(id); });
  act("publish", async () => { const v = await q(sb.rpc("publish_generation", { p_generation_id: g.id, p_notes: null })); toast(`Escala publicada (versão ${v}).`); renderPeriod(id); });
  act("arch", async () => { if (!confirm("Arquivar este período? As datas ficam livres para um novo período.")) { busy(document.getElementById("arch"), false); return; } await q(sb.rpc("archive_period", { p_period_id: id })); location.hash = "escalas"; });

  if (running) {
    kickWorker();
    kickTimer = setInterval(kickWorker, 30000);
    pollTimer = setInterval(async () => {
      const { data } = await sb.from("schedule_generations").select("status").eq("id", g.id).single();
      if (data && data.status !== "QUEUED" && data.status !== "RUNNING") { stopTimers(); renderPeriod(id); }
    }, 4000);
  }
}

function wireScheduleTools(periodId, g, running) {
  const xb = document.getElementById("xlsx"), pb = document.getElementById("pdf");
  const run = async (b, fn) => { busy(b, true, "Gerando…"); try { await fn(); } catch (e) { toast(errMsg(e), true); } finally { busy(b, false); } };
  xb.onclick = () => run(xb, exportXlsx);
  pb.onclick = () => run(pb, exportPdf);

  const startBtn = document.getElementById("edit-start"), bar = document.getElementById("editbar"), chooser = document.getElementById("chooser");
  const changes = new Map();
  let editing = false;
  if (running || !CURRENT || g.status !== "DONE") startBtn.disabled = true;
  const counter = () => {
    document.getElementById("edit-count").textContent = `${changes.size} alteração${changes.size === 1 ? "" : "ões"}`;
    document.getElementById("edit-save").disabled = changes.size === 0;
  };
  const shiftsActive = CURRENT ? CURRENT.shifts.filter((x) => x.active) : [];
  startBtn.onclick = () => {
    editing = true; bar.hidden = false; startBtn.hidden = true;
    document.querySelectorAll('.grid .c[data-ed="1"]').forEach((c) => { c.setAttribute("role", "button"); c.tabIndex = 0; c.style.cursor = "pointer"; });
    counter();
  };
  document.getElementById("edit-cancel").onclick = () => renderPeriod(periodId);
  const setCell = (cell, type, sid) => {
    const key = cell.dataset.e + "|" + cell.dataset.d;
    const origT = cell.dataset.t, origS = CURRENT.ASH[cell.dataset.e + cell.dataset.d] || null;
    if (type === origT && (sid || null) === origS) changes.delete(key);
    else changes.set(key, { employee_id: cell.dataset.e, date: cell.dataset.d, type, shift_template_id: type === "WORK" ? (sid || null) : null });
    const sh = sid ? CURRENT.SH[sid] : null;
    cell.className = "c " + (type === "REST" ? "F" : "") + (sh && sh.remote ? " R" : sh && shiftInfo(sh).isNight ? " N" : "") + (wdOf(cell.dataset.d) === 6 ? " sun" : "") + (changes.has(key) ? " CH" : "");
    cell.textContent = type === "REST" ? "F" : sh ? CURRENT.AB[sid] : "T";
    counter();
  };
  const openChooser = (cell) => {
    const emp = CURRENT.emps.find((x) => x.id === cell.dataset.e);
    const opts = [["REST", "", "Folga"], ...(shiftsActive.length ? shiftsActive.map((x) => ["WORK", x.id, `${x.abbr} · ${x.name} ${hhmm(x.start_time)}–${hhmm(x.end_time)}`]) : [["WORK", "", "Trabalho"]])];
    chooser.innerHTML = `<div class="row" style="justify-content:space-between;margin-bottom:8px"><b>${esc(emp ? emp.name : "")} · ${WD[wdOf(cell.dataset.d)]} ${br(cell.dataset.d)}</b><button class="btn ghost" data-x>Fechar</button></div>
      <div class="row">${opts.map(([t, sid, l]) => `<button class="btn ${t === "REST" ? "teal" : ""}" data-t="${t}" data-s="${esc(sid)}">${esc(l)}</button>`).join("")}</div>`;
    chooser.hidden = false;
    chooser.querySelector("[data-x]").onclick = () => { chooser.hidden = true; };
    chooser.querySelectorAll("[data-t]").forEach((b) => (b.onclick = () => { setCell(cell, b.dataset.t, b.dataset.s); chooser.hidden = true; }));
  };
  const grid = document.querySelector(".grid");
  grid.addEventListener("click", (ev) => {
    const cell = ev.target.closest('.c[data-ed="1"]');
    if (editing && cell) openChooser(cell);
  });
  grid.addEventListener("keydown", (ev) => {
    const cell = ev.target.closest('.c[data-ed="1"]');
    if (editing && cell && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); openChooser(cell); }
  });
  const save = document.getElementById("edit-save");
  save.onclick = async () => {
    busy(save, true, "Salvando…");
    try {
      await q(sb.rpc("request_manual_generation", { p_base_generation_id: g.id, p_changes: [...changes.values()] }));
      kickWorker();
      toast("Alterações enviadas. O validador está conferindo a nova versão.");
      renderPeriod(periodId);
    } catch (e) { toast(errMsg(e), true); busy(save, false); }
  };
}

async function scheduleView(per, g) {
  const [snapRow, assigns, issues] = await Promise.all([
    q(sb.from("schedule_generations").select("input_snapshot").eq("id", g.id).single()),
    fetchAll(() => sb.from("schedule_assignments").select("employee_id,work_date,type,shift_template_id,starts_at,ends_at").eq("generation_id", g.id).order("work_date")),
    q(sb.from("validation_issues").select("code,severity,message,employee_id,dates").eq("generation_id", g.id)),
  ]);
  const snap = snapRow.input_snapshot || { employees: [] };
  const [pos, shifts] = await Promise.all([getPositions(), getShifts(true)]);
  const posName = Object.fromEntries(pos.map((p) => [p.code, p.name]));
  const SH = Object.fromEntries(shifts.map((x) => [x.id, x]));
  const AB = Object.fromEntries(shifts.map((x) => [x.id, x.abbr || shiftAbbr([x])[x.id]]));
  const ASH = {}; assigns.forEach((a) => { if (a.shift_template_id) ASH[a.employee_id + a.work_date] = a.shift_template_id; });
  const days = []; for (let d = per.start_date; d <= per.end_date; d = addDays(d, 1)) days.push(d);
  const A = {}; assigns.forEach((a) => (A[a.employee_id + a.work_date] = a.type));
  const emps = [...snap.employees].sort((a, b) => (a.position_id + a.name).localeCompare(b.position_id + b.name, "pt-BR"));
  const sym = { WORK: ["", "T"], REST: ["F", "F"], ABSENCE: ["A", ""], OFF_CONTRACT: ["O", ""], HOLIDAY: ["H", "H"] };
  // folga fixa (regra da pessoa vale mais que a da função) e preferência, a partir do snapshot congelado
  const rdr = snap.rest_day_rules || [];
  const fixedRest = (e, d) => {
    const wd = wdOf(d);
    const own = rdr.filter((r) => r.employee_id === e.id && r.weekdays.includes(wd));
    const rules = own.length ? own : rdr.filter((r) => r.position_id && r.position_id === e.position_id && r.weekdays.includes(wd));
    return rules.some((r) => r.kind === "FIXED_REST");
  };
  const preferred = (e, d) => { const p = e.preferences || {}; return (p.rest_weekdays || []).includes(wdOf(d)) || (p.rest_dates || []).includes(d); };
  const excess = issues.filter((i) => i.code === "EXCESS_REST");
  const excessDays = new Set(excess.flatMap((i) => (i.dates || []).map((d) => i.employee_id + d)));
  let last = "", rows = "";
  const KIND = { WORK: "WORK", REST: "REST", ABSENCE: "ABSENCE", OFF_CONTRACT: "OFF", HOLIDAY: "HOLIDAY" };
  const groups = [];
  emps.forEach((e) => {
    if (e.position_id !== last) { last = e.position_id; groups.push({ position: posName[e.position_id] || e.position_id, rows: [] }); rows += `<tr class="grp"><td colspan="${days.length + 3}">${esc(posName[e.position_id] || e.position_id)}</td></tr>`; }
    const mrow = { name: e.name, cells: [] };
    groups[groups.length - 1].rows.push(mrow);
    const cells = days.map((d) => {
      const t = A[e.id + d], sid = ASH[e.id + d], sh = SH[sid];
      let kind = KIND[t] || "OFF";
      let [cls, txt] = sym[t] || ["O", "?"];
      let tip = `${e.name} ${br(d)}`;
      if (sh) { txt = AB[sid]; tip += ` · ${sh.name} ${hhmm(sh.start_time)}–${hhmm(sh.end_time)}${sh.remote ? " (remoto)" : ""}`; if (sh.remote) { cls += " R"; kind = "REMOTE"; } else if (shiftInfo(sh).isNight) { cls += " N"; kind = "NIGHT"; } }
      let excessCell = false;
      if (t === "REST") {
        if (fixedRest(e, d)) { txt = "FF"; cls += " FX"; tip += " · folga fixa"; kind = "FF"; }
        else if (preferred(e, d)) { txt = "FP"; tip += " · folga preferida atendida"; kind = "FP"; }
        if (excessDays.has(e.id + d)) { cls += " EX"; tip += " · semana com folgas além do regime"; excessCell = true; }
      }
      mrow.cells.push({ code: txt === "?" ? "" : (t === "OFF_CONTRACT" ? "–" : t === "ABSENCE" ? "A" : txt), kind, excess: excessCell, tip });
      const editable = t === "WORK" || t === "REST";
      return `<td><div class="c ${cls} ${wdOf(d) === 6 ? "sun" : ""}" title="${esc(tip)}" data-e="${esc(e.id)}" data-d="${d}" data-t="${esc(t || "")}"${editable ? ' data-ed="1"' : ""}>${esc(txt)}</div></td>`;
    }).join("");
    const rest = days.filter((d) => A[e.id + d] === "REST").length, sun = days.filter((d) => wdOf(d) === 6 && A[e.id + d] === "REST").length;
    mrow.restCount = rest; mrow.sundayOff = sun;
    rows += `<tr><td class="nm">${esc(e.name)}</td>${cells}<td class="tot">${rest}</td><td class="tot">${sun}</td></tr>`;
  });
  const order = { ERROR: 0, WARNING: 1, INFO: 2 }, LBL = { ERROR: "Erro", WARNING: "Aviso", INFO: "Info" };
  issues.sort((a, b) => order[a.severity] - order[b.severity]);
  const nErr = issues.filter((i) => i.severity === "ERROR").length;
  const extraOf = (i) => { const m = /, (\d+) a mais/.exec(i.message); return m ? +m[1] : 1; };
  const byPerson = {};
  excess.forEach((i) => { const e = emps.find((x) => x.id === i.employee_id); if (!e) return; (byPerson[e.name] ||= { n: 0, causes: new Set() }); byPerson[e.name].n += extraOf(i); byPerson[e.name].causes.add((i.message.split("Causa provável: ")[1] || "").trim()); });
  const excessBox = Object.keys(byPerson).length ? `<div class="panel" style="border-color:var(--claret)">
      <h3 style="margin-bottom:6px">Folgas além do necessário</h3>
      <p class="small muted" style="margin-top:0">Essas pessoas ficaram com mais folgas do que o regime pede. Os dias aparecem com contorno vermelho na escala.</p>
      <ul class="iss">${Object.entries(byPerson).sort((a, b) => b[1].n - a[1].n).map(([name, v]) => `<li><span class="tag WARNING">+${v.n}</span><span><b>${esc(name)}</b>: ${v.n} folga(s) a mais no período. ${esc([...v.causes][0] || "")}</span></li>`).join("")}</ul>
    </div>` : "";
  // modelo para Excel/PDF
  const tz = (S.est && S.est.timezone) || "America/Sao_Paulo";
  const fmtTs = (ts) => (ts ? new Intl.DateTimeFormat("pt-BR", { timeZone: tz, day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }).format(new Date(ts)) : "");
  const STATUS = { WORK: "Trabalho", REST: "Folga", ABSENCE: "Ausência", HOLIDAY: "Feriado (fechado)", OFF_CONTRACT: "Fora do contrato" };
  const usedShifts = shifts.filter((x) => assigns.some((a) => a.shift_template_id === x.id));
  CURRENT = {
    g, per, days, emps, A, ASH, SH, AB, shifts,
    model: {
      title: `Escala de folgas · ${br(per.start_date)} a ${br(per.end_date)}`,
      company: S.tenant.name, unit: S.est.name, unitSlug: slug(S.est.name), periodSlug: per.start_date,
      periodLabel: `${br(per.start_date)} a ${br(per.end_date)}`,
      versionLabel: `Versão nº ${g.number}${g.solver_status === "MANUAL" ? " (editada à mão)" : ""}`, versionNumber: g.number,
      statusLabel: g.approved_at ? "Aprovada" : nErr ? `Rascunho com ${nErr} erro(s): não aprovada` : "Rascunho: ainda não aprovada",
      generatedAt: new Date().toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" }),
      days: days.map((d) => ({ iso: d, wd: WD[wdOf(d)], dayNum: parse(d).getDate(), isSunday: wdOf(d) === 6 })),
      groups,
      legend: [
        ...usedShifts.map((x) => ({ code: AB[x.id], label: `${x.name} · ${hhmm(x.start_time)}–${hhmm(x.end_time)}${x.remote ? " (remoto)" : ""}`, kind: x.remote ? "REMOTE" : shiftInfo(x).isNight ? "NIGHT" : "WORK" })),
        ...(usedShifts.length ? [] : [{ code: "T", label: "Trabalho", kind: "WORK" }]),
        { code: "F", label: "Folga", kind: "REST" }, { code: "FF", label: "Folga fixa", kind: "FF" }, { code: "FP", label: "Folga preferida atendida", kind: "FP" },
        { code: "A", label: "Ausência (férias, afastamento)", kind: "ABSENCE" }, { code: "H", label: "Feriado (unidade fechada)", kind: "HOLIDAY" },
      ],
      detail: emps.flatMap((e) => days.map((d) => {
        const a = assigns.find((x) => x.employee_id === e.id && x.work_date === d) || {};
        const sh = SH[a.shift_template_id];
        return { name: e.name, position: posName[e.position_id] || e.position_id, date: br(d), weekday: WD[wdOf(d)],
          status: STATUS[a.type] || "", shift: sh ? `${AB[sh.id]} · ${sh.name}` : "", start: fmtTs(a.starts_at), end: fmtTs(a.ends_at) };
      })),
      issues: issues.map((i) => ({ severity: LBL[i.severity], message: i.message })),
    },
  };
  const verdict = g.solver_status === "INFEASIBLE"
    ? `<div class="panel"><p class="err">Não existe escala que cumpra todas as regras com a equipe e a cobertura atuais.</p><p class="small">Veja abaixo onde falta gente. Ajuste a cobertura, contrate ou mude férias e gere de novo. A grade mostra só um rascunho para referência e não pode ser aprovada.</p></div>`
    : nErr ? `<div class="panel"><p class="err">${nErr} erro(s) encontrados pelo validador.</p></div>`
    : `<div class="panel"><b style="color:var(--teal)">✓ Escala sem erros:</b> folgas, horas, dias seguidos, domingos e cobertura conferidos${g.solver_status === "MANUAL" ? ", inclusive as alterações feitas à mão" : ""}.</div>`;
  return `${verdict}${excessBox}
    <div class="legend"><span><i style="background:var(--work)"></i>Trabalho</span><span><i style="background:var(--teal)"></i>F = folga</span><span><b>FF</b> = folga fixa</span><span><b>FP</b> = folga preferida atendida</span><span><i style="background:var(--teal);outline:2px solid var(--claret)"></i>Folga além do regime</span><span><i style="background:repeating-linear-gradient(135deg,var(--claret) 0 3px,transparent 3px 7px)"></i>Ausência</span><span><i style="border:1px dashed var(--line)"></i>Fora do contrato</span><span><i style="background:var(--band);outline:1px solid var(--line)"></i>Feriado (fechado)</span>${shifts.filter((x) => assigns.some((a) => a.shift_template_id === x.id)).map((x) => `<span><b>${esc(AB[x.id])}</b> = ${esc(x.name)} ${hhmm(x.start_time)}–${hhmm(x.end_time)}${x.remote ? " (remoto)" : ""}</span>`).join("")}</div>
    <div class="row" id="tools">
      <button class="btn" id="edit-start">Editar escala</button>
      <button class="btn ghost" id="xlsx">Baixar Excel</button>
      <button class="btn ghost" id="pdf">Baixar PDF</button>
    </div>
    <div class="panel" id="editbar" hidden style="position:sticky;top:8px;z-index:5;border-color:var(--teal)">
      <div class="row" style="justify-content:space-between">
        <span><b>Modo de edição:</b> toque num dia de trabalho ou folga para trocar. <span id="edit-count" class="pill">0 alteração</span></span>
        <span class="row"><button class="btn pri" id="edit-save" disabled>Salvar como nova versão</button><button class="btn ghost" id="edit-cancel">Descartar</button></span>
      </div>
      <p class="small muted" style="margin:6px 0 0">Ausências, feriados e dias fora do contrato não mudam aqui: ajuste no cadastro. Ao salvar, o validador confere tudo de novo e a versão atual continua guardada.</p>
    </div>
    <div id="chooser" class="panel" hidden style="position:fixed;left:50%;bottom:16px;transform:translateX(-50%);z-index:20;max-width:min(560px,calc(100vw - 32px));box-shadow:0 8px 30px rgba(0,0,0,.25)"></div>
    <div class="scroll"><table class="grid"><thead><tr><th class="nm">Pessoa</th>${days.map((d) => `<th class="${wdOf(d) === 6 ? "sun" : ""}">${WD[wdOf(d)]}<br>${parse(d).getDate()}</th>`).join("")}<th>Folgas</th><th title="Domingos de folga no período">Dom.<br>folga</th></tr></thead><tbody>${rows}</tbody></table></div>
    <div class="panel"><h3 style="margin-bottom:10px">Ocorrências</h3>${issues.length ? `<ul class="iss">${issues.map((i) => `<li><span class="tag ${i.severity}">${LBL[i.severity]}</span><span>${esc(i.message)}</span></li>`).join("")}</ul>` : `<p class="muted">Nenhuma.</p>`}</div>`;
}

// ---------------------------------------------------------------- exportação (bibliotecas carregadas sob demanda)
let CURRENT = null; // escala aberta: modelo de exportação e dados para edição
const loaded = {};
function loadScript(src) {
  if (!loaded[src]) loaded[src] = new Promise((ok, fail) => {
    const el = document.createElement("script");
    el.src = src; el.onload = ok; el.onerror = () => fail(new Error("Não foi possível carregar " + src));
    document.head.appendChild(el);
  });
  return loaded[src];
}
function download(blob, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
}
async function exportXlsx() {
  await loadScript("vendor/exceljs-4.4.0.min.js");
  const buf = await window.SFExport.toXlsx(CURRENT.model, window.ExcelJS);
  download(new Blob([buf], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" }), window.SFExport.fileBase(CURRENT.model) + ".xlsx");
}
async function exportPdf() {
  await loadScript("vendor/jspdf-2.5.2.umd.min.js");
  await loadScript("vendor/jspdf-autotable-3.8.4.min.js");
  const doc = window.SFExport.toPdf(CURRENT.model, window.jspdf.jsPDF);
  download(doc.output("blob"), window.SFExport.fileBase(CURRENT.model) + ".pdf");
}

// ---------------------------------------------------------------- regras, dias de folga e feriados
const RULES = {
  MIN_REST_DAYS_PER_WEEK: { label: "Folgas mínimas por semana", key: "days", fmt: (v) => `${v} dia(s)`, weaker: "lower", step: 1, min: 0, max: 7 },
  MAX_WEEKLY_HOURS: { label: "Horas semanais máximas", key: "hours", fmt: (v) => `${String(v).replace(".", ",")}h`, weaker: "higher", step: 0.5, min: 1, max: 80 },
  MAX_DAILY_HOURS: { label: "Jornada diária máxima", key: "hours", fmt: (v) => `${String(v).replace(".", ",")}h`, weaker: "higher", step: 0.25, min: 1, max: 24 },
  MAX_CONSECUTIVE_WORK_DAYS: { label: "Máximo de dias seguidos de trabalho", key: "days", fmt: (v) => `${v} dias`, weaker: "higher", step: 1, min: 1, max: 13 },
  SUNDAY_REST_FREQUENCY: { label: "Folga no domingo: no mínimo 1 a cada", key: "every_n_sundays", fmt: (v) => `${v} domingos`, weaker: "higher", step: 1, min: 1, max: 10 },
  MIN_REST_BETWEEN_SHIFTS: { label: "Descanso mínimo entre jornadas", key: "hours", fmt: (v) => `${String(v).replace(".", ",")}h`, weaker: "lower", step: 0.5, min: 1, max: 24 },
};
// espelha app.default_rule_value no banco
const defaultRule = (type, date) => ({
  MIN_REST_DAYS_PER_WEEK: date >= "2026-12-16" ? 2 : 1,
  MAX_WEEKLY_HOURS: date >= "2027-12-16" ? 40 : date >= "2026-12-16" ? 42 : 44,
  MAX_DAILY_HOURS: 8, MAX_CONSECUTIVE_WORK_DAYS: 6, SUNDAY_REST_FREQUENCY: 3, MIN_REST_BETWEEN_SHIFTS: 11,
}[type]);
const isWeaker = (type, v, date) => (RULES[type].weaker === "lower" ? v < defaultRule(type, date) : v > defaultRule(type, date));
const NATIONAL_HOLIDAYS = [
  ["2026-12-25", "Natal"], ["2027-01-01", "Confraternização Universal"], ["2027-03-26", "Paixão de Cristo"],
  ["2027-04-21", "Tiradentes"], ["2027-05-01", "Dia do Trabalho"], ["2027-09-07", "Independência do Brasil"],
  ["2027-10-12", "Nossa Senhora Aparecida"], ["2027-11-02", "Finados"], ["2027-11-15", "Proclamação da República"],
  ["2027-11-20", "Dia Nacional de Zumbi e da Consciência Negra"], ["2027-12-25", "Natal"],
];

async function renderRules() {
  const canApprove = ["owner", "hr_admin"].includes(S.role);
  const [rules, pos, team, rdr, hol] = await Promise.all([
    q(sb.from("rule_versions").select("id,rule_type,params,effective_from,effective_to,scope_job_position_id,scope_employee_id,source_ref,status,created_at").eq("tenant_id", S.tenant.id).neq("status", "RETIRED").order("rule_type").order("effective_from")),
    getPositions(), getTeam(),
    q(sb.from("rest_day_rules").select("id,kind,weekdays,job_position_id,employee_id").eq("establishment_id", S.est.id).order("created_at")),
    q(sb.from("holidays").select("id,date,name,closed").eq("establishment_id", S.est.id).gte("date", addDays(today(), -31)).order("date")),
  ]);
  const posName = Object.fromEntries(pos.map((p) => [p.id, p.name]));
  const empName = Object.fromEntries(team.map((e) => [e.id, e.full_name]));
  const t = today();
  // regra geral valendo hoje, por tipo
  const current = {};
  rules.filter((r) => r.status === "APPROVED" && !r.scope_job_position_id && !r.scope_employee_id && r.effective_from <= t && (!r.effective_to || r.effective_to >= t))
    .forEach((r) => { if (!current[r.rule_type] || r.effective_from > current[r.rule_type].effective_from) current[r.rule_type] = r; });
  const ST = { APPROVED: ["Aprovada", "ok"], DRAFT: ["Rascunho", "wait"] };
  const valOf = (r) => r.params[RULES[r.rule_type].key];
  const posOpts = pos.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("");
  const chk = (name) => `<div class="chk">${WD.map((d, i) => `<label><input type="checkbox" name="${name}" value="${i}">${d}</label>`).join("")}</div>`;

  shell("regras", `
  <section class="band"><div class="wrap stack">
    <h1>Regras da escala</h1>
    <p class="muted">Tudo o que o motor respeita ao montar as folgas: limites de jornada, dias em que a folga é fixa ou não pode acontecer, e feriados.</p>
    <div class="grid2" style="grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr))">
      ${Object.entries(RULES).map(([k, d]) => `<div class="panel"><div class="small muted">${d.label}</div><div style="font-size:28px;font-weight:800">${current[k] ? esc(d.fmt(valOf(current[k]))) : "–"}</div>${current[k] && isWeaker(k, valOf(current[k]), t) ? `<span class="pill bad">exceção por norma coletiva</span>` : ""}</div>`).join("")}
    </div>
  </div></section>

  <section class="sec"><div class="wrap stack">
    <h2>Domingos de folga</h2>
    <form id="f-sun" class="panel form">
      <p class="muted small" style="margin:0">Como dividir os domingos de folga entre as pessoas da mesma função em ${esc(S.est.name)}. A folga mínima por lei (ex.: 1 domingo a cada 3) vale em todos os modos.</p>
      <div class="stack" style="gap:8px">
        ${[["equal", "Iguais no período", "Todos da mesma função ficam com a mesma quantidade de domingos de folga, com no máximo 1 de diferença. Ex.: 2 para cada."],
           ["rotate", "Compensar mês a mês", "Quem teve mais domingos de folga nas escalas publicadas dos últimos 3 meses recebe menos agora, e vice-versa. Ex.: X teve 3 e Y teve 2; no mês seguinte X fica com 2 e Y com 3."],
           ["free", "Livre", "Só o mínimo legal. O sistema prioriza a cobertura e as preferências de folga."]]
          .map(([v, l, h]) => `<label style="display:flex;gap:10px;align-items:flex-start;font-weight:500"><input type="radio" name="pol" value="${v}" ${(S.est.sunday_policy || "equal") === v ? "checked" : ""} style="min-height:auto;margin-top:4px"><span><b>${l}</b><br><span class="small muted">${h}</span></span></label>`).join("")}
      </div>
      <div class="row"><button class="btn pri" type="submit">Salvar</button><span class="err"></span></div>
    </form>
  </div></section>

  <section class="sec" style="padding-top:0"><div class="wrap stack">
    <h2>Limites de jornada</h2>
    <p class="muted small">Para mudar um limite, crie uma nova versão com a data em que passa a valer. A versão anterior fica guardada no histórico. Valores menos protetivos que o padrão legal só podem ser aprovados com o fundamento, por exemplo a cláusula da convenção coletiva.</p>
    <form id="f-rule" class="panel form">
      <h3>Nova versão de regra</h3>
      <div class="grid2">
        <label>Regra<select name="type" id="rt">${Object.entries(RULES).map(([k, d]) => `<option value="${k}">${d.label}</option>`).join("")}</select></label>
        <label>Valor<input name="value" id="rv" type="number" required></label>
        <label>Vale a partir de<input name="from" type="date" value="${t}" required></label>
        <label>Para<select name="pos"><option value="">Todas as pessoas</option>
          ${pos.length ? `<optgroup label="Uma função">${pos.map((p) => `<option value="p:${p.id}">${esc(p.name)}</option>`).join("")}</optgroup>` : ""}
          ${team.length ? `<optgroup label="Uma pessoa">${team.map((e) => `<option value="e:${e.id}">${esc(e.full_name)}</option>`).join("")}</optgroup>` : ""}
        </select></label>
      </div>
      <label>Fundamento (lei, convenção ou acordo coletivo)<input name="src" id="rs" maxlength="500" placeholder="Ex.: CCT Comércio de SP 2026/2027, cláusula 14ª"></label>
      <p class="small" id="rhint"></p>
      ${canApprove ? `<label style="display:flex;gap:8px;align-items:center;font-weight:500"><input type="checkbox" name="now" checked style="min-height:auto"> Aprovar agora</label>` : `<p class="small muted">Você cria o rascunho; o dono da conta ou o administrador de RH aprova.</p>`}
      <div class="row"><button class="btn pri" type="submit">Salvar</button><span class="err"></span></div>
    </form>
    ${team.length ? `<form id="f-intern" class="panel form">
      <h3>Atalho: limites de estágio</h3>
      <p class="small muted">Cria duas regras só para a pessoa: até 6h por dia e 30h por semana (Lei 11.788/2008, art. 10, II, para ensino superior, profissional ou médio regular). Ajuste também as horas por dia do contrato em Equipe.</p>
      <div class="row"><label style="flex:1;min-width:220px">Estagiário(a)<select name="emp">${team.map((e) => `<option value="${e.id}">${esc(e.full_name)}</option>`).join("")}</select></label>
      <button class="btn pri" type="submit" style="align-self:end">Aplicar limites</button><span class="err" style="align-self:end"></span></div>
    </form>` : ""}
    <div class="scroll"><table class="list"><thead><tr><th>Regra</th><th>Valor</th><th>Para</th><th>Vigência</th><th>Situação</th><th>Fundamento</th><th></th></tr></thead><tbody>
      ${rules.map((r) => `<tr><td data-l="Regra">${RULES[r.rule_type].label}</td><td data-l="Valor" class="num"><b>${esc(RULES[r.rule_type].fmt(valOf(r)))}</b></td>
        <td data-l="Para">${r.scope_employee_id ? esc(empName[r.scope_employee_id] || "Pessoa desligada") : r.scope_job_position_id ? esc(posName[r.scope_job_position_id] || "Função") : "Todas"}</td>
        <td data-l="Vigência" class="num">${r.effective_from <= "2000-01-01" ? "desde sempre" : "a partir de " + br(r.effective_from)}${r.effective_to ? " até " + br(r.effective_to) : ""}</td>
        <td data-l="Situação"><span class="pill ${(ST[r.status] || ["", ""])[1]}">${(ST[r.status] || ["–"])[0]}</span>${current[r.rule_type] && current[r.rule_type].id === r.id ? ` <span class="pill">valendo hoje</span>` : ""}</td>
        <td data-l="Fundamento" class="small">${esc(r.source_ref || "")}</td>
        <td>${canApprove && r.status === "DRAFT" ? `<button class="btn pri" data-ap="${r.id}">Aprovar</button> <button class="btn ghost" data-rt="${r.id}">Descartar</button>` : ""}${canApprove && r.status === "APPROVED" && (r.scope_job_position_id || r.scope_employee_id) ? `<button class="btn ghost" data-rt="${r.id}">Encerrar</button>` : ""}</td></tr>`).join("")}
    </tbody></table></div>
  </div></section>

  <section class="sec" style="padding-top:0"><div class="wrap stack">
    <h2>Dias de folga</h2>
    <p class="muted small">Defina dias em que alguém <b>não pode folgar</b> (ex.: ninguém do caixa folga no sábado) ou tem <b>folga fixa</b> (ex.: a Ana sempre folga na segunda). A regra de uma pessoa vale mais que a da função dela. Diferente da preferência, aqui é obrigatório.</p>
    ${rdr.length ? `<div class="scroll"><table class="list"><thead><tr><th>Para</th><th>Regra</th><th>Dias</th><th></th></tr></thead><tbody>
      ${rdr.map((x) => `<tr><td data-l="Para"><b>${esc(x.employee_id ? empName[x.employee_id] || "Pessoa desligada" : posName[x.job_position_id] || "Função")}</b>${x.job_position_id ? ` <span class="small muted">(função inteira)</span>` : ""}</td>
        <td data-l="Regra"><span class="pill ${x.kind === "FIXED_REST" ? "ok" : "bad"}">${x.kind === "FIXED_REST" ? "Folga fixa" : "Não pode folgar"}</span></td>
        <td data-l="Dias">${x.weekdays.slice().sort().map((d) => WDL[d]).join(", ")}</td>
        <td><button class="btn ghost" data-drd="${x.id}">Remover</button></td></tr>`).join("")}</tbody></table></div>` : `<div class="empty">Nenhuma regra de dia de folga ainda.</div>`}
    <form id="f-rdr" class="panel form">
      <h3>Nova regra de dia de folga</h3>
      <div class="grid2">
        <label>Tipo<select name="kind"><option value="NO_REST">Não pode folgar</option><option value="FIXED_REST">Folga fixa</option></select></label>
        <label>Para<select name="target" required>
          ${pos.length ? `<optgroup label="Função inteira">${pos.map((p) => `<option value="p:${p.id}">${esc(p.name)}</option>`).join("")}</optgroup>` : ""}
          ${team.length ? `<optgroup label="Pessoa">${team.map((e) => `<option value="e:${e.id}">${esc(e.full_name)}</option>`).join("")}</optgroup>` : ""}
        </select></label>
      </div>
      <label>Dias da semana${chk("wd")}</label>
      <div class="row"><button class="btn pri" type="submit" ${pos.length ? "" : "disabled"}>Adicionar</button><span class="err"></span></div>
    </form>
  </div></section>

  <section class="sec" style="padding-top:0"><div class="wrap stack">
    <h2>Feriados · ${esc(S.est.name)}</h2>
    <p class="muted small">Com a unidade <b>fechada</b>, ninguém é escalado e o dia não conta como folga: as folgas da semana continuam garantidas. Com a unidade <b>aberta</b>, a escala segue normal e o sistema lista quem trabalhou, para a folga compensatória ou o pagamento em dobro.</p>
    <div class="panel row" style="justify-content:space-between">
      <span>Feriados nacionais de dez/2026 e 2027. Estaduais e municipais você adiciona abaixo.</span>
      <span class="row"><select id="nat-closed" aria-label="Nos feriados nacionais a unidade"><option value="true">Unidade fecha</option><option value="false">Unidade abre</option></select><button class="btn" id="nat">Adicionar nacionais</button></span>
    </div>
    ${hol.length ? `<div class="scroll"><table class="list"><thead><tr><th>Data</th><th>Feriado</th><th>Unidade</th><th></th></tr></thead><tbody>
      ${hol.map((h) => `<tr><td data-l="Data" class="num"><b>${br(h.date)}</b> <span class="small muted">${WD[wdOf(h.date)]}</span></td><td data-l="Feriado">${esc(h.name)}</td>
        <td data-l="Unidade"><select data-hc="${h.id}" aria-label="Unidade em ${esc(h.name)}"><option value="true" ${h.closed ? "selected" : ""}>Fechada</option><option value="false" ${h.closed ? "" : "selected"}>Aberta</option></select></td>
        <td><button class="btn ghost" data-dh="${h.id}">Remover</button></td></tr>`).join("")}</tbody></table></div>` : `<div class="empty">Nenhum feriado cadastrado.</div>`}
    <form id="f-hol" class="panel form">
      <h3>Adicionar feriado</h3>
      <div class="grid2">
        <label>Data<input type="date" name="date" required></label>
        <label>Nome<input name="name" required maxlength="80" placeholder="Ex.: Aniversário da cidade"></label>
        <label>Unidade<select name="closed"><option value="true">Fechada</option><option value="false">Aberta</option></select></label>
      </div>
      <div class="row"><button class="btn pri" type="submit">Adicionar</button><span class="err"></span></div>
    </form>
  </div></section>`);

  // dica ao vivo do formulário de regra
  const rt = document.getElementById("rt"), rv = document.getElementById("rv"), hint = document.getElementById("rhint");
  const fromI = document.querySelector("#f-rule [name=from]");
  const syncHint = (resetValue) => {
    const d = RULES[rt.value], def = defaultRule(rt.value, fromI.value || t);
    Object.assign(rv, { step: d.step, min: d.min, max: d.max });
    if (resetValue) rv.value = current[rt.value] ? valOf(current[rt.value]) : def;
    const v = parseFloat(rv.value);
    hint.innerHTML = isNaN(v) ? "" : isWeaker(rt.value, v, fromI.value || t)
      ? `<span class="err">Menos protetivo que o padrão legal (${esc(d.fmt(def))}). Informe o fundamento: sem ele a regra não pode ser aprovada.</span>`
      : `<span class="muted">Dentro do padrão legal (${esc(d.fmt(def))}).</span>`;
  };
  rt.onchange = () => syncHint(true); rv.oninput = () => syncHint(false); fromI.onchange = () => syncHint(false);
  syncHint(true);

  onSubmit("f-rule", async (fd) => {
    const type = fd.get("type"), v = parseFloat(fd.get("value")), from = fd.get("from"), src = fd.get("src").trim();
    if (isWeaker(type, v, from) && src.length < 10) throw new Error("Para um valor menos protetivo que o padrão, informe o fundamento (convenção ou acordo coletivo).");
    const params = { [RULES[type].key]: RULES[type].step < 1 ? v : Math.round(v) };
    const row = await q(sb.from("rule_versions").insert({ tenant_id: S.tenant.id, rule_type: type, params, effective_from: from, scope_job_position_id: fd.get("pos").startsWith("p:") ? fd.get("pos").slice(2) : null, scope_employee_id: fd.get("pos").startsWith("e:") ? fd.get("pos").slice(2) : null, source_ref: src || null }).select("id").single());
    if (canApprove && fd.get("now")) await q(sb.rpc("approve_rule_version", { p_rule_id: row.id }));
    toast(canApprove && fd.get("now") ? "Regra aprovada. Vale nas próximas escalas geradas." : "Rascunho criado.");
    renderRules();
  });
  onSubmit("f-sun", async (fd) => {
    const pol = fd.get("pol");
    await q(sb.from("establishments").update({ sunday_policy: pol }).eq("id", S.est.id));
    S.est.sunday_policy = pol;
    toast("Divisão de domingos salva. Vale nas próximas escalas geradas.");
  });
  onSubmit("f-intern", async (fd) => {
    const emp = fd.get("emp"), src = "Lei 11.788/2008 (estágio), art. 10, II: até 6h/dia e 30h/semana";
    const rows = await q(sb.from("rule_versions").insert([
      { tenant_id: S.tenant.id, rule_type: "MAX_DAILY_HOURS", params: { hours: 6 }, effective_from: t, scope_employee_id: emp, source_ref: src },
      { tenant_id: S.tenant.id, rule_type: "MAX_WEEKLY_HOURS", params: { hours: 30 }, effective_from: t, scope_employee_id: emp, source_ref: src },
    ]).select("id"));
    if (canApprove) for (const r of rows) await q(sb.rpc("approve_rule_version", { p_rule_id: r.id }));
    toast(canApprove ? "Limites de estágio aplicados." : "Rascunhos criados: o dono da conta precisa aprovar.");
    renderRules();
  });
  onSubmit("f-rdr", async (fd) => {
    const wds = fd.getAll("wd").map(Number);
    if (!wds.length) throw new Error("Marque pelo menos um dia da semana.");
    const [kind, id] = fd.get("target").split(":");
    await q(sb.from("rest_day_rules").insert({ tenant_id: S.tenant.id, establishment_id: S.est.id, kind: fd.get("kind"), weekdays: wds, job_position_id: kind === "p" ? id : null, employee_id: kind === "e" ? id : null, created_by: S.session.user.id }));
    toast("Regra de dia de folga adicionada."); renderRules();
  });
  onSubmit("f-hol", async (fd) => {
    await q(sb.from("holidays").insert({ tenant_id: S.tenant.id, establishment_id: S.est.id, date: fd.get("date"), name: fd.get("name").trim(), closed: fd.get("closed") === "true" }));
    toast("Feriado adicionado."); renderRules();
  });
  const act = (sel, fn) => $app.querySelectorAll(sel).forEach((b) => (b.onclick = async () => { busy(b, true); try { await fn(b); renderRules(); } catch (e) { toast(errMsg(e), true); busy(b, false); } }));
  act("[data-ap]", (b) => q(sb.rpc("approve_rule_version", { p_rule_id: b.dataset.ap })).then(() => toast("Regra aprovada.")));
  act("[data-rt]", (b) => q(sb.rpc("retire_rule_version", { p_rule_id: b.dataset.rt })));
  act("[data-drd]", (b) => q(sb.from("rest_day_rules").delete().eq("id", b.dataset.drd)));
  act("[data-dh]", (b) => q(sb.from("holidays").delete().eq("id", b.dataset.dh)));
  act("#nat", () => {
    const closed = document.getElementById("nat-closed").value === "true";
    const rows = NATIONAL_HOLIDAYS.filter(([d]) => d >= t).map(([date, name]) => ({ tenant_id: S.tenant.id, establishment_id: S.est.id, date, name, closed }));
    return q(sb.from("holidays").upsert(rows, { onConflict: "establishment_id,date", ignoreDuplicates: true })).then(() => toast("Feriados nacionais adicionados."));
  });
  $app.querySelectorAll("[data-hc]").forEach((s) => (s.onchange = async () => {
    try { await q(sb.from("holidays").update({ closed: s.value === "true" }).eq("id", s.dataset.hc)); toast("Feriado atualizado."); }
    catch (e) { toast(errMsg(e), true); }
  }));
}

// ---------------------------------------------------------------- início
window.addEventListener("hashchange", route);
(async () => {
  const { data } = await sb.auth.getSession();
  S.session = data.session;
  sb.auth.onAuthStateChange((ev, session) => {
    const prev = S.session;
    S.session = session;
    if (ev === "PASSWORD_RECOVERY") { renderNewPassword(); return; }
    // entra no app sempre que há sessão e a tela de login está aberta (ex.: sessão antiga
    // renovada depois de uma queda do servidor), ou quando o usuário muda/sai
    const userChanged = (prev && prev.user && prev.user.id) !== (session && session.user && session.user.id);
    if (ev === "SIGNED_OUT" || (session && (userChanged || S.onAuthScreen) && (ev === "SIGNED_IN" || ev === "TOKEN_REFRESHED"))) {
      setTimeout(async () => { try { await loadContext(); } catch (e) { toast(errMsg(e), true); } route(); }, 0);
    }
  });
  try { await loadContext(); } catch (e) { toast(errMsg(e), true); }
  route();
})();
})();
