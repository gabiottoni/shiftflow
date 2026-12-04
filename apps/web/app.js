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
  S.tenant = S.est = S.role = null;
  if (!S.session) return;
  const m = await q(sb.from("tenant_memberships").select("role, tenant_id, tenants(name)").eq("user_id", S.session.user.id));
  if (!m.length) return;
  const mine = m.find((x) => HR_ROLES.includes(x.role)) || m[0];
  S.role = mine.role;
  S.tenant = { id: mine.tenant_id, name: mine.tenants ? mine.tenants.name : "" };
  const ests = await q(sb.from("establishments").select("id,name,timezone,week_start").eq("tenant_id", S.tenant.id).order("created_at"));
  S.est = ests[0] || null;
}

function stopTimers() { clearInterval(pollTimer); clearInterval(kickTimer); pollTimer = kickTimer = null; }

async function route() {
  stopTimers();
  if (!S.session) return renderAuth();
  if (!S.tenant) return renderOnboarding();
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
  const nav = [["escalas", "Escalas"], ["equipe", "Equipe"], ["funcoes", "Funções e cobertura"], ["regras", "Regras"]];
  $app.innerHTML = `
  <header class="top"><div class="wrap">
    <div class="brand">Shift<b>Flow</b></div>
    <nav class="nav" aria-label="Seções">${nav.map(([k, l]) => `<a href="#${k}" ${active === k ? 'aria-current="page"' : ""}>${l}</a>`).join("")}</nav>
    <div class="who"><span>${esc(S.tenant.name)} · ${esc(S.est ? S.est.name : "")}</span><button class="btn ghost" id="logout">Sair</button></div>
  </div></header>
  <main>${html}</main>`;
  document.getElementById("logout").onclick = async () => { await sb.auth.signOut(); };
}

// ---------------------------------------------------------------- login e cadastro
function renderAuth(mode = "login", note = "") {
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
    <h1>Cadastre sua empresa</h1>
    <p class="muted">Leva um minuto. Você poderá cadastrar a equipe logo depois.</p>
    <label>Nome da empresa<input name="company" required minlength="2" placeholder="Ex.: Mercado Bom Preço"></label>
    <label>Nome da unidade (loja, filial)<input name="est" required minlength="2" placeholder="Ex.: Loja Centro"></label>
    <label>Fuso horário<select name="tz">${zones.map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select></label>
    <button class="btn pri" type="submit">Cadastrar e continuar</button>
    <p class="err"></p>
    <button class="btn ghost" type="button" id="out">Sair</button>
  </form></div>`;
  document.getElementById("out").onclick = () => sb.auth.signOut();
  onSubmit("f-onb", async (fd) => {
    await q(sb.rpc("create_company", { p_company_name: fd.get("company"), p_establishment_name: fd.get("est"), p_timezone: fd.get("tz") }));
    await loadContext();
    toast("Empresa cadastrada! Agora crie as funções da equipe.");
    location.hash = "funcoes";
    route();
  });
}

// ---------------------------------------------------------------- dados comuns
async function getPositions() {
  return q(sb.from("job_positions").select("id,code,name").eq("tenant_id", S.tenant.id).order("name"));
}
async function getTeam() {
  const [emps, contracts] = await Promise.all([
    q(sb.from("employees").select("id,employee_code,full_name,active").eq("tenant_id", S.tenant.id).eq("active", true).order("full_name")),
    q(sb.from("employment_contracts").select("id,employee_id,job_position_id,start_date,end_date,daily_minutes,work_days_per_week").eq("establishment_id", S.est.id)),
  ]);
  const byEmp = {};
  contracts.forEach((c) => { if (!byEmp[c.employee_id] || c.start_date > byEmp[c.employee_id].start_date) byEmp[c.employee_id] = c; });
  return emps.filter((e) => byEmp[e.id]).map((e) => ({ ...e, contract: byEmp[e.id] }));
}

// ---------------------------------------------------------------- funções e cobertura
async function renderPositions() {
  const [pos, cov] = await Promise.all([
    getPositions(),
    q(sb.from("coverage_requirements").select("id,job_position_id,min_staff,max_staff,weekdays,specific_date").eq("establishment_id", S.est.id)),
  ]);
  const grid = (p) => {
    const rows = cov.filter((c) => c.job_position_id === p.id && !c.specific_date);
    const val = (d, k) => { const r = rows.find((c) => c.weekdays.length === 1 && c.weekdays[0] === d) || rows.find((c) => !c.weekdays.length); return r ? (r[k] ?? "") : ""; };
    return `<form class="panel form" data-pos="${p.id}">
      <div class="row" style="justify-content:space-between"><h3>${esc(p.name)}</h3><button type="button" class="btn danger" data-del="${p.id}">Excluir função</button></div>
      <div class="scroll"><table class="cov"><thead><tr><th></th>${WD.map((d) => `<th class="small muted">${d}</th>`).join("")}</tr></thead><tbody>
        <tr><td class="small"><b>Mínimo</b></td>${WD.map((_, d) => `<td><input type="number" min="0" max="99" name="min${d}" value="${esc(val(d, "min_staff") || 0)}" aria-label="Mínimo ${WDL[d]}"></td>`).join("")}</tr>
        <tr><td class="small"><b>Máximo</b></td>${WD.map((_, d) => `<td><input type="number" min="0" max="99" name="max${d}" value="${esc(val(d, "max_staff"))}" placeholder="–" aria-label="Máximo ${WDL[d]}"></td>`).join("")}</tr>
      </tbody></table></div>
      <p class="small muted">Quantas pessoas desta função precisam estar trabalhando em cada dia. Máximo é opcional.</p>
      <div class="row"><button class="btn pri" type="submit">Salvar cobertura</button><span class="err"></span></div>
    </form>`;
  };
  shell("funcoes", `
  <section class="band"><div class="wrap stack">
    <h1>Funções e cobertura</h1>
    <p class="muted">Crie as funções (caixa, repositor, atendente…) e diga quantas pessoas de cada uma você precisa por dia.</p>
    <form id="f-pos" class="row"><label style="flex:1;min-width:220px">Nova função<input name="name" required placeholder="Ex.: Caixa"></label><button class="btn pri" type="submit" style="align-self:end">Adicionar</button><span class="err" style="align-self:end"></span></form>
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
  $app.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => {
    if (!confirm("Excluir esta função e a cobertura dela?")) return;
    try {
      await q(sb.from("coverage_requirements").delete().eq("job_position_id", b.dataset.del).eq("establishment_id", S.est.id));
      await q(sb.from("job_positions").delete().eq("id", b.dataset.del));
      toast("Função excluída."); renderPositions();
    } catch (e) { toast(errMsg(e), true); }
  }));
  $app.querySelectorAll("form[data-pos]").forEach((f) => f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const pid = f.dataset.pos, fd = new FormData(f), btn = f.querySelector("[type=submit]"), out = f.querySelector(".err");
    out.textContent = "";
    const rows = [];
    for (let d = 0; d < 7; d++) {
      const mn = parseInt(fd.get("min" + d) || "0", 10), mxRaw = fd.get("max" + d), mx = mxRaw === "" ? null : parseInt(mxRaw, 10);
      if (mx !== null && mx < mn) { out.textContent = `${WDL[d]}: o máximo não pode ser menor que o mínimo.`; return; }
      if (mn > 0 || mx !== null) rows.push({ tenant_id: S.tenant.id, establishment_id: S.est.id, job_position_id: pid, min_staff: mn, max_staff: mx, weekdays: [d] });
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
  const [pos, team, abs, prefs] = await Promise.all([
    getPositions(), getTeam(),
    q(sb.from("employee_absences").select("id,employee_id,type,start_date,end_date").eq("tenant_id", S.tenant.id).gte("end_date", addDays(today(), -60)).order("start_date")),
    q(sb.from("employee_preferences").select("employee_id,rest_weekdays").eq("tenant_id", S.tenant.id)),
  ]);
  const posName = Object.fromEntries(pos.map((p) => [p.id, p.name]));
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
        <label>Dias de trabalho por semana<input name="days" type="number" min="1" max="7" value="5" required></label>
        <label>Data de admissão<input name="start" type="date" value="${today()}" required></label>
        <label>Matrícula (opcional)<input name="code" placeholder="gerada se vazia"></label>
      </div>
      <label>Prefere folgar em (opcional)${wdChecks("pref")}</label>
      <div class="row"><button class="btn pri" type="submit">Adicionar</button><span class="err"></span></div>
    </form>`}
  </div></section>
  <section class="sec"><div class="wrap stack">
    ${team.length ? `<div class="scroll"><table class="list"><thead><tr><th>Nome</th><th>Função</th><th>Jornada</th><th>Admissão</th><th>Prefere folgar</th><th>Ausências</th><th></th></tr></thead><tbody>
      ${team.map((e) => {
        const a = abs.filter((x) => x.employee_id === e.id);
        return `<tr><td data-l="Nome"><b>${esc(e.full_name)}</b><br><span class="small muted">${esc(e.employee_code)}</span></td>
          <td data-l="Função">${esc(posName[e.contract.job_position_id] || "")}</td>
          <td data-l="Jornada" class="num">${(e.contract.daily_minutes / 60).toLocaleString("pt-BR")}h × ${e.contract.work_days_per_week} dias</td>
          <td data-l="Admissão" class="num">${br(e.contract.start_date)}</td>
          <td data-l="Prefere folgar">${(prefOf[e.id] || []).map((d) => WD[d]).join(", ") || "–"}</td>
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
      <form id="f-pref" class="panel form"><h3>Preferência de folga</h3>
        <label>Pessoa<select name="emp">${empOpts}</select></label>
        <label>Prefere folgar em${wdChecks("pref")}</label>
        <p class="small muted">É um desejo, não uma regra: o sistema atende quando dá e avisa quando não dá.</p>
        <div class="row"><button class="btn pri" type="submit">Salvar</button><span class="err"></span></div>
      </form>
    </div>
    <form id="f-csv" class="panel form"><h3>Importar planilha (CSV)</h3>
      <p class="small muted">Colunas na ordem: <b>nome; função; horas por dia; dias por semana; admissão (dd/mm/aaaa)</b>. A função precisa existir com o mesmo nome. Separador ; ou ,</p>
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
  const savePref = async (empId, wds) => {
    if (!wds.length) { await q(sb.from("employee_preferences").delete().eq("employee_id", empId)); return; }
    await q(sb.from("employee_preferences").upsert({ tenant_id: S.tenant.id, employee_id: empId, rest_weekdays: wds, updated_at: new Date().toISOString() }));
  };

  onSubmit("f-emp", async (fd) => {
    const id = await addEmployee({ name: fd.get("name").trim(), posId: fd.get("pos"), hours: +fd.get("hours"), days: +fd.get("days"), start: fd.get("start"), code: fd.get("code").trim() });
    const wds = fd.getAll("pref").map(Number);
    if (wds.length) await savePref(id, wds);
    toast("Pessoa adicionada."); renderTeam();
  });
  onSubmit("f-abs", async (fd) => {
    if (fd.get("e") < fd.get("s")) throw new Error("O fim não pode ser antes do início.");
    await q(sb.from("employee_absences").insert({ tenant_id: S.tenant.id, employee_id: fd.get("emp"), type: fd.get("type"), start_date: fd.get("s"), end_date: fd.get("e") }));
    toast("Ausência registrada."); renderTeam();
  });
  onSubmit("f-pref", async (fd) => { await savePref(fd.get("emp"), fd.getAll("pref").map(Number)); toast("Preferência salva."); renderTeam(); });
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

async function scheduleView(per, g) {
  const [snapRow, assigns, issues] = await Promise.all([
    q(sb.from("schedule_generations").select("input_snapshot").eq("id", g.id).single()),
    fetchAll(() => sb.from("schedule_assignments").select("employee_id,work_date,type").eq("generation_id", g.id).order("work_date")),
    q(sb.from("validation_issues").select("code,severity,message").eq("generation_id", g.id)),
  ]);
  const snap = snapRow.input_snapshot || { employees: [] };
  const pos = await getPositions();
  const posName = Object.fromEntries(pos.map((p) => [p.code, p.name]));
  const days = []; for (let d = per.start_date; d <= per.end_date; d = addDays(d, 1)) days.push(d);
  const A = {}; assigns.forEach((a) => (A[a.employee_id + a.work_date] = a.type));
  const emps = [...snap.employees].sort((a, b) => (a.position_id + a.name).localeCompare(b.position_id + b.name, "pt-BR"));
  const sym = { WORK: ["", "T"], REST: ["F", "F"], ABSENCE: ["A", ""], OFF_CONTRACT: ["O", ""] };
  let last = "", rows = "";
  emps.forEach((e) => {
    if (e.position_id !== last) { last = e.position_id; rows += `<tr class="grp"><td colspan="${days.length + 3}">${esc(posName[e.position_id] || e.position_id)}</td></tr>`; }
    const cells = days.map((d) => { const t = A[e.id + d], [cls, txt] = sym[t] || ["O", "?"]; return `<td><div class="c ${cls} ${wdOf(d) === 6 ? "sun" : ""}" title="${esc(e.name)} ${br(d)}">${txt}</div></td>`; }).join("");
    const rest = days.filter((d) => A[e.id + d] === "REST").length, sun = days.filter((d) => wdOf(d) === 6 && A[e.id + d] === "WORK").length;
    rows += `<tr><td class="nm">${esc(e.name)}</td>${cells}<td class="tot">${rest}</td><td class="tot">${sun}</td></tr>`;
  });
  const order = { ERROR: 0, WARNING: 1, INFO: 2 }, LBL = { ERROR: "Erro", WARNING: "Aviso", INFO: "Info" };
  issues.sort((a, b) => order[a.severity] - order[b.severity]);
  const nErr = issues.filter((i) => i.severity === "ERROR").length;
  const verdict = g.solver_status === "INFEASIBLE"
    ? `<div class="panel"><p class="err">Não existe escala que cumpra todas as regras com a equipe e a cobertura atuais.</p><p class="small">Veja abaixo onde falta gente. Ajuste a cobertura, contrate ou mude férias e gere de novo. A grade mostra só um rascunho para referência e não pode ser aprovada.</p></div>`
    : nErr ? `<div class="panel"><p class="err">${nErr} erro(s) encontrados pelo validador.</p></div>`
    : `<div class="panel"><b style="color:var(--teal)">✓ Escala sem erros:</b> folgas, horas, dias seguidos, domingos e cobertura conferidos.</div>`;
  return `${verdict}
    <div class="legend"><span><i style="background:var(--work)"></i>Trabalho</span><span><i style="background:var(--teal)"></i>Folga</span><span><i style="background:repeating-linear-gradient(135deg,var(--claret) 0 3px,transparent 3px 7px)"></i>Ausência</span><span><i style="border:1px dashed var(--line)"></i>Fora do contrato</span></div>
    <div class="scroll"><table class="grid"><thead><tr><th class="nm">Pessoa</th>${days.map((d) => `<th class="${wdOf(d) === 6 ? "sun" : ""}">${WD[wdOf(d)]}<br>${parse(d).getDate()}</th>`).join("")}<th>Folgas</th><th>Dom.</th></tr></thead><tbody>${rows}</tbody></table></div>
    <div class="panel"><h3 style="margin-bottom:10px">Ocorrências</h3>${issues.length ? `<ul class="iss">${issues.map((i) => `<li><span class="tag ${i.severity}">${LBL[i.severity]}</span><span>${esc(i.message)}</span></li>`).join("")}</ul>` : `<p class="muted">Nenhuma.</p>`}</div>`;
}

// ---------------------------------------------------------------- regras
async function renderRules() {
  const rules = await q(sb.from("rule_versions").select("rule_type,params,effective_from,effective_to,source_ref,status").eq("tenant_id", S.tenant.id).order("rule_type").order("effective_from"));
  const L = { MIN_REST_DAYS_PER_WEEK: ["Folgas mínimas por semana", (p) => `${p.days} dia(s)`], MAX_WEEKLY_HOURS: ["Horas semanais máximas", (p) => `${p.hours}h`], MAX_DAILY_HOURS: ["Jornada diária máxima", (p) => `${p.hours}h`], MAX_CONSECUTIVE_WORK_DAYS: ["Dias seguidos de trabalho", (p) => `máx. ${p.days}`], SUNDAY_REST_FREQUENCY: ["Folga no domingo", (p) => `1 a cada ${p.every_n_sundays}`] };
  shell("regras", `
  <section class="band"><div class="wrap stack">
    <h1>Regras aplicadas</h1>
    <p class="muted">Estas são as regras que o motor respeita em toda escala. Elas mudam sozinhas na data de vigência, como a passagem para 42h e 2 folgas em 16/12/2026.</p>
    <div class="panel"><b>Importante:</b> as regras padrão do piloto seguem a EC 141/2026 e o Decreto 13.173/2026, mas precisam ser revisadas pela assessoria jurídica da empresa, principalmente se houver convenção coletiva (CCT/ACT) do setor.</div>
  </div></section>
  <section class="sec"><div class="wrap"><table class="list"><thead><tr><th>Regra</th><th>Valor</th><th>Vigência</th><th>Fonte</th></tr></thead><tbody>
    ${rules.map((r) => `<tr><td data-l="Regra"><b>${L[r.rule_type][0]}</b></td><td data-l="Valor" class="num">${esc(L[r.rule_type][1](r.params))}</td><td data-l="Vigência" class="num">${r.effective_from <= "2000-01-01" ? "desde sempre" : "a partir de " + br(r.effective_from)}${r.effective_to ? " até " + br(r.effective_to) : ""}</td><td data-l="Fonte" class="small">${esc(r.source_ref || "")}</td></tr>`).join("")}
  </tbody></table></div></section>`);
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
    if ((ev === "SIGNED_IN" && !prev) || ev === "SIGNED_OUT") {
      setTimeout(async () => { try { await loadContext(); } catch (e) { toast(errMsg(e), true); } route(); }, 0);
    }
  });
  try { await loadContext(); } catch (e) { toast(errMsg(e), true); }
  route();
})();
})();
