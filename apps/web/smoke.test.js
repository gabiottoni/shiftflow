// Rodar: npm i jsdom@24 exceljs@4.4.0 jspdf@2.5.2 jspdf-autotable@3.8.4 && node apps/web/smoke.test.js apps/web
// Smoke test do app web com um Supabase simulado em memória.
const { JSDOM } = require("jsdom");
const fs = require("fs");
const path = require("path");
const WEB = process.argv[2];

function makeDb() {
  const T = "t1", E = "est1", U = "u1";
  const db = {
    tenant_memberships: [{ role: "owner", tenant_id: T, user_id: U, tenants: { name: "Mercado Teste" } }],
    establishments: [{ id: E, tenant_id: T, name: "Loja Centro", timezone: "America/Sao_Paulo", week_start: 0, created_at: "1" }],
    job_positions: [{ id: "p1", tenant_id: T, code: "caixa", name: "Caixa", work_regime: "5x2", regime_basis: null }],
    coverage_requirements: [{ id: "c1", establishment_id: E, job_position_id: "p1", min_staff: 1, max_staff: null, weekdays: [0], specific_date: null }],
    employees: [{ id: "e1", tenant_id: T, employee_code: "001", full_name: "Ana <b>", active: true }],
    employment_contracts: [{ id: "k1", employee_id: "e1", establishment_id: E, job_position_id: "p1", start_date: "2026-01-01", end_date: null, daily_minutes: 480, work_days_per_week: 5 }],
    employee_absences: [], employee_preferences: [],
    schedule_periods: [{ id: "per1", establishment_id: E, start_date: "2026-12-14", end_date: "2026-12-20", status: "DRAFT", created_at: "1" }],
    schedule_generations: [{ id: "g1", period_id: "per1", number: 1, status: "DONE", solver_status: "OPTIMAL", publishable: true, approved_at: null, created_at: "2026-12-04T10:00:00Z",
      input_snapshot: { employees: [{ id: "e1", name: "Ana <b>", position_id: "caixa", preferences: { rest_weekdays: [5] } }],
        rest_day_rules: [{ kind: "FIXED_REST", weekdays: [6], employee_id: "e1" }] } }],
    schedule_publications: [],
    schedule_assignments: ["14","15","16","17","18","19","20"].map((d, i) => ({ employee_id: "e1", generation_id: "g1", work_date: `2026-12-${d}`, type: i > 4 ? "REST" : "WORK", shift_template_id: i > 4 ? null : (i === 4 ? "s2" : "s1") })),
    validation_issues: [{ generation_id: "g1", code: "PREFERENCE_UNMET", severity: "WARNING", message: "Aviso <i>teste</i>" },
      { generation_id: "g1", code: "EXCESS_REST", severity: "WARNING", employee_id: "e1", dates: ["2026-12-19", "2026-12-20"],
        message: "Ana <b>: 4 folga(s) na semana de 14/12/2026, 2 a mais do que o regime 5x2 pede. Causa provável: o máximo de pessoas de caixa já estava preenchido em 19/12." }],
    rule_versions: [
      { id: "r1", tenant_id: T, rule_type: "MAX_WEEKLY_HOURS", params: { hours: 42 }, effective_from: "2026-12-16", effective_to: "2027-12-15", source_ref: "EC 141", status: "APPROVED", scope_job_position_id: null },
      { id: "r2", tenant_id: T, rule_type: "MIN_REST_DAYS_PER_WEEK", params: { days: 2 }, effective_from: "2026-12-16", effective_to: null, source_ref: "EC 141 <script>", status: "APPROVED", scope_job_position_id: null },
      { id: "r3", tenant_id: T, rule_type: "MAX_DAILY_HOURS", params: { hours: 9 }, effective_from: "2027-01-01", effective_to: null, source_ref: null, status: "DRAFT", scope_job_position_id: "p1" },
    ],
    rest_day_rules: [{ id: "d1", establishment_id: E, kind: "NO_REST", weekdays: [5], job_position_id: "p1", employee_id: null },
      { id: "d2", establishment_id: E, kind: "FIXED_REST", weekdays: [6], job_position_id: null, employee_id: "e1" }],
    holidays: [{ id: "h1", establishment_id: E, date: "2026-12-25", name: "Natal", closed: true }],
    shift_templates: [
      { id: "s1", establishment_id: E, code: "manha", abbr: "M", remote: false, name: "Manhã", start_time: "06:00:00", end_time: "14:20:00", break_minutes: 60, active: true },
      { id: "s2", establishment_id: E, code: "noite", abbr: "N", remote: false, name: "Noite", start_time: "22:00:00", end_time: "06:00:00", break_minutes: 60, active: true },
      { id: "s3", establishment_id: E, code: "home", abbr: "HO", remote: true, name: "Home office", start_time: "09:00:00", end_time: "18:00:00", break_minutes: 60, active: true },
    ],
    employee_allowed_shifts: [{ tenant_id: T, employee_id: "e1", shift_template_id: "s1" }],
  };
  const calls = [];
  class Q {
    constructor(t) { this.t = t; this.f = []; this.op = "select"; this.r = null; this.one = false; }
    select() { return this; } order() { return this; } limit() { return this; } range() { return this; }
    eq(k, v) { this.f.push((r) => r[k] === v); return this; }
    not(k, op, v) { this.f.push((r) => (op === "is" && v === null ? r[k] != null : r[k] !== v)); return this; }
    neq(k, v) { this.f.push((r) => r[k] !== v); return this; }
    gte(k, v) { this.f.push((r) => r[k] >= v); return this; }
    is(k, v) { this.f.push((r) => (r[k] ?? null) === v); return this; }
    single() { this.one = true; return this; }
    insert(r) { this.op = "insert"; this.r = r; return this; }
    upsert(r) { this.op = "insert"; this.r = r; return this; }
    update(r) { this.op = "update"; this.r = r; return this; }
    delete() { this.op = "delete"; return this; }
    then(res, rej) {
      calls.push([this.op, this.t, this.r]);
      const rows = (db[this.t] || []);
      let data;
      if (this.op === "insert") { const items = [].concat(this.r).map((x) => ({ id: "new" + calls.length, ...x })); rows.push(...items); data = this.one ? items[0] : items; }
      else if (this.op === "update") { rows.filter((r) => this.f.every((f) => f(r))).forEach((r) => Object.assign(r, this.r)); data = null; }
      else if (this.op === "delete") { db[this.t] = rows.filter((r) => !this.f.every((f) => f(r))); data = null; }
      else { const out = rows.filter((r) => this.f.every((f) => f(r))); data = this.one ? out[0] : out; }
      return Promise.resolve({ data, error: null }).then(res, rej);
    }
  }
  const session = { user: { id: U } };
  let listener = null;
  return {
    db, calls,
    client: {
      from: (t) => new Q(t),
      rpc: (fn, args) => { calls.push(["rpc", fn, args]); return Promise.resolve({ data: fn === "publish_generation" ? 1 : "x", error: null }); },
      auth: {
        _session: session,
        getSession: async () => ({ data: { session: makeDb.loggedIn ? session : null } }),
        onAuthStateChange: (cb) => { listener = cb; },
        signInWithPassword: async () => { makeDb.loggedIn = true; listener("SIGNED_IN", session); return { data: { session }, error: null }; },
        signUp: async () => ({ data: { session: null }, error: null }),
        signOut: async () => ({ error: null }),
      },
    },
  };
}

async function run(loggedIn, hash, setup) {
  makeDb.loggedIn = loggedIn;
  const mock = makeDb();
  if (setup) setup(mock.db);
  const html = fs.readFileSync(path.join(WEB, "index.html"), "utf8").replace(/<script src=[^>]+><\/script>/g, "");
  const dom = new JSDOM(html, { runScripts: "outside-only", url: "https://gabiottoni.github.io/shiftflow/" + (hash || "") });
  const w = dom.window;
  const errors = [];
  w.addEventListener("error", (e) => errors.push(e.message));
  w.addEventListener("unhandledrejection", (e) => errors.push(String(e.reason)));
  w.confirm = () => true;
  w.fetch = async () => ({});
  w.SHIFTFLOW_CONFIG = { supabaseUrl: "x", supabaseKey: "y", workerUrl: "" };
  w.supabase = { createClient: () => mock.client };
  // bibliotecas de exportação: carregadas "sob demanda" (simula o onload do <script>)
  w.ExcelJS = require("exceljs");
  w.jspdf = { jsPDF: require("jspdf").jsPDF };
  require("jspdf-autotable");
  const origAppend = w.document.head.appendChild.bind(w.document.head);
  w.document.head.appendChild = (el) => { if (el.tagName === "SCRIPT") { setTimeout(() => el.onload && el.onload(), 0); return el; } return origAppend(el); };
  w.URL.createObjectURL = () => "blob:teste";
  w.URL.revokeObjectURL = () => {};
  w.__downloads = [];
  w.HTMLAnchorElement.prototype.click = function () { w.__downloads.push(this.download); };
  w.eval(fs.readFileSync(path.join(WEB, "export.js"), "utf8"));
  w.eval(fs.readFileSync(path.join(WEB, "app.js"), "utf8"));
  await new Promise((r) => setTimeout(r, 80));
  return { w, mock, errors, text: () => w.document.getElementById("app").textContent, html: () => w.document.getElementById("app").innerHTML };
}

(async () => {
  let fails = 0;
  const check = (name, cond) => { console.log((cond ? "OK   " : "FALHA") + " " + name); if (!cond) fails++; };

  let t = await run(false);
  check("tela de login", t.text().includes("Entrar") && t.text().includes("Criar conta"));
  t.w.document.querySelector('[data-m="signup"]').click();
  await new Promise((r) => setTimeout(r, 20));
  const f = t.w.document.getElementById("f-auth");
  f.elements.email.value = "rh@empresa.com"; f.elements.password.value = "senha12345";
  f.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 50));
  check("cadastro pede confirmação de e-mail", t.text().includes("Enviamos um link de confirmação"));
  const f2 = t.w.document.getElementById("f-auth");
  f2.elements.email.value = "rh@empresa.com"; f2.elements.password.value = "senha12345";
  f2.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 100));
  check("login leva às escalas", t.text().includes("Escalas de folgas"));
  check("sem erros JS (login)", !t.errors.length);

  t = await run(true, "#escalas");
  check("lista de períodos", t.text().includes("14/12/2026 a 20/12/2026"));

  t = await run(true, "#periodo/per1");
  check("grade da escala", t.w.document.querySelectorAll(".c").length === 7);
  check("folgas em teal", t.w.document.querySelectorAll(".c.F").length === 2);
  check("coluna Dom. conta domingos de folga", [...t.w.document.querySelectorAll(".grid tbody tr")].some((tr) => tr.lastElementChild && tr.lastElementChild.textContent === "1") && t.text().includes("folga"));
  check("folga fixa FF no domingo", [...t.w.document.querySelectorAll(".c.FX")].map((c) => c.textContent).join() === "FF");
  check("folga preferida FP no sábado", [...t.w.document.querySelectorAll(".c.F")].some((c) => c.textContent === "FP"));
  check("folgas em excesso contornadas", t.w.document.querySelectorAll(".c.EX").length === 2);
  check("quadro de folgas além do necessário", t.text().includes("Folgas além do necessário") && t.text().includes("+2") && t.text().includes("máximo de pessoas de caixa"));
  check("nome escapado na grade", t.html().includes("Ana &lt;b&gt;") && t.w.document.querySelectorAll(".grid b").length === 0);
  check("ocorrência escapada", t.html().includes("&lt;i&gt;teste"));
  check("aprovar habilitado", !t.w.document.getElementById("approve").disabled);
  t.w.document.getElementById("approve").click();
  await new Promise((r) => setTimeout(r, 50));
  check("rpc approve chamada", t.mock.calls.some((c) => c[0] === "rpc" && c[1] === "approve_generation"));
  check("sem erros JS (período)", !t.errors.length);

  // exportações
  t = await run(true, "#periodo/per1");
  t.w.document.getElementById("xlsx").click();
  await new Promise((r) => setTimeout(r, 400));
  t.w.document.getElementById("pdf").click();
  await new Promise((r) => setTimeout(r, 400));
  check("baixa Excel e PDF", t.w.__downloads.some((n) => /^escala-loja-centro-2026-12-14-v1\.xlsx$/.test(n)) && t.w.__downloads.some((n) => /\.pdf$/.test(n)));
  check("sem erros JS (exportação)", !t.errors.length);

  // edição manual
  t = await run(true, "#periodo/per1");
  t.w.document.getElementById("edit-start").click();
  check("barra de edição aparece", !t.w.document.getElementById("editbar").hidden);
  const workCell = t.w.document.querySelector('.grid .c[data-ed="1"][data-t="WORK"]');
  workCell.click();
  const chooser = t.w.document.getElementById("chooser");
  check("escolha mostra folga e turnos", !chooser.hidden && chooser.textContent.includes("Folga") && chooser.textContent.includes("M ·"));
  chooser.querySelector('[data-t="REST"]').click();
  check("célula vira folga destacada", workCell.textContent === "F" && workCell.classList.contains("CH"));
  check("contador de alterações", t.w.document.getElementById("edit-count").textContent.includes("1 alteração"));
  const restCell = t.w.document.querySelector('.grid .c[data-ed="1"][data-t="REST"]');
  restCell.click();
  t.w.document.querySelector('#chooser [data-s="s2"]').click();
  check("folga vira turno da noite", restCell.textContent === "N" && restCell.classList.contains("N"));
  workCell.click();
  t.w.document.querySelector('#chooser [data-s="s1"]').click();
  check("voltar ao original desfaz a alteração", !workCell.classList.contains("CH") && t.w.document.getElementById("edit-count").textContent.includes("1 alteração"));
  check("dia de ausência/feriado não é editável", !t.w.document.querySelector('.grid .c[data-t="ABSENCE"][data-ed]'));
  t.w.document.getElementById("edit-save").click();
  await new Promise((r) => setTimeout(r, 80));
  const mc = t.mock.calls.find((c) => c[0] === "rpc" && c[1] === "request_manual_generation");
  check("salva nova versão com as alterações", mc && mc[2].p_base_generation_id === "g1" && mc[2].p_changes.length === 1
    && mc[2].p_changes[0].type === "WORK" && mc[2].p_changes[0].shift_template_id === "s2");
  check("sem erros JS (edição)", !t.errors.length);

  t = await run(true, "#equipe");
  check("equipe lista pessoa", t.text().includes("8h · 5x2"));
  const fe = t.w.document.getElementById("f-emp");
  fe.elements.name.value = "Bruno"; fe.querySelector('[name=pref][value="6"]').checked = true;
  fe.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 80));
  check("insere funcionário + contrato + preferência", ["employees", "employment_contracts", "employee_preferences"].every((tb) => t.mock.calls.some((c) => c[0] === "insert" && c[1] === tb)));
  check("sem erros JS (equipe)", !t.errors.length);

  t = await run(true, "#funcoes");
  const fc = t.w.document.querySelector("form[data-pos]");
  check("cobertura pré-preenchida", fc.querySelector("[name=min0]").value === "1");
  fc.querySelector("[name=min5]").value = "3";
  fc.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 50));
  const ins = t.mock.calls.find((c) => c[0] === "insert" && c[1] === "coverage_requirements");
  check("salva cobertura por dia", ins && ins[2].length === 2 && ins[2].some((r) => r.weekdays[0] === 5 && r.min_staff === 3));
  check("sem erros JS (funções)", !t.errors.length);

  t = await run(true, "#periodo/per1");
  check("grade mostra turno M", [...t.w.document.querySelectorAll(".c")].filter((c) => c.textContent === "M").length === 4);
  check("noite destacada", t.w.document.querySelectorAll(".c.N").length === 1 && t.w.document.querySelector(".c.N").textContent === "N");
  check("legenda de turnos", t.text().includes("Manhã 06:00–14:20"));

  t = await run(true, "#funcoes");
  const freg = t.w.document.querySelector("form[data-reg]");
  check("regime aparece na função", freg && freg.elements.regime.value === "5x2" && t.text().includes("5 dias de trabalho"));
  freg.elements.regime.value = "12x36"; freg.elements.regime.dispatchEvent(new t.w.Event("change"));
  freg.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 50));
  check("12x36 sem fundamento é recusado", freg.querySelector(".err").textContent.includes("59-A") && !t.mock.calls.some((c) => c[0] === "update" && c[1] === "job_positions"));
  freg.elements.basis.value = "Acordo coletivo 2026, cláusula 3ª";
  freg.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 50));
  const ru = t.mock.calls.find((c) => c[0] === "update" && c[1] === "job_positions");
  check("salva regime 12x36 com fundamento", ru && ru[2].work_regime === "12x36" && ru[2].regime_basis.includes("cláusula"));
  t = await run(true, "#funcoes");
  check("turnos listados com hora noturna", t.text().includes("22:00 às 06:00 (dia seguinte)") && t.text().includes("8h") && t.text().includes("noturno"));
  check("linhas de cobertura por turno", !!t.w.document.querySelector('[name="s_s1_0"]') && !!t.w.document.querySelector('[name="s_s2_6"]'));
  const fcs = t.w.document.querySelector("form[data-pos]");
  fcs.querySelector('[name="s_s2_5"]').value = "2";
  fcs.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 60));
  const covIns = t.mock.calls.filter((c) => c[0] === "insert" && c[1] === "coverage_requirements").pop();
  check("salva cobertura do turno da noite", covIns && covIns[2].some((r) => r.shift_template_id === "s2" && r.weekdays[0] === 5 && r.min_staff === 2));
  const fsh = t.w.document.getElementById("f-shift");
  fsh.elements.abbr.value = "t1"; fsh.elements.name.value = "Tarde"; fsh.elements.start.value = "14:00"; fsh.elements.end.value = "22:20"; fsh.elements.brk.value = "60";
  fsh.dispatchEvent(new t.w.Event("input"));
  check("prévia do turno", t.w.document.getElementById("shint").textContent.includes("7h20 de trabalho"));
  fsh.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 60));
  const shIns = t.mock.calls.find((c) => c[0] === "insert" && c[1] === "shift_templates");
  check("cria turno com sigla", shIns && shIns[2].code === "tarde" && shIns[2].abbr === "T1" && shIns[2].start_time === "14:00" && shIns[2].remote === false);
  check("tabela mostra siglas e remoto", t.text().includes("HO") && t.text().includes("remoto"));
  check("sem erros JS (turnos)", !t.errors.length);

  t = await run(true, "#funcoes");
  t.w.document.querySelector('[data-sedit="s1"]').click();
  const fe2 = t.w.document.getElementById("f-shift");
  check("editar preenche o turno", fe2.elements.abbr.value === "M" && fe2.elements.start.value === "06:00" && fe2.elements.id.value === "s1");
  fe2.elements.abbr.value = "M1"; fe2.elements.start.value = "09:00"; fe2.elements.end.value = "18:00";
  fe2.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 60));
  const upd = t.mock.calls.find((c) => c[0] === "update" && c[1] === "shift_templates");
  check("salva edição do turno", upd && upd[2].abbr === "M1" && upd[2].start_time === "09:00");
  t = await run(true, "#funcoes");
  const fe3 = t.w.document.getElementById("f-shift");
  fe3.elements.abbr.value = "HO"; fe3.elements.name.value = "Outro"; fe3.elements.start.value = "08:00"; fe3.elements.end.value = "12:00";
  fe3.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 60));
  check("recusa sigla repetida", fe3.querySelector(".err").textContent.includes("HO"));

  t = await run(true, "#equipe");
  check("equipe mostra turno fixo", t.text().includes("Fixo: Manhã"));
  check("equipe mostra regime e folgas", t.text().includes("8h · 5x2") && t.text().includes("fixa: dom"));
  check("dias por semana travados pelo regime", t.w.document.getElementById("f-emp").elements.days.disabled === true);
  const fr3 = t.w.document.getElementById("f-rest");
  check("folgas da pessoa pré-preenchidas", fr3.querySelector('[name=fix][value="6"]').checked);
  fr3.querySelector('[name=no][value="6"]').checked = true;
  fr3.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 60));
  check("recusa fixa e não-pode no mesmo dia", fr3.querySelector(".err").textContent.includes("Domingo"));
  fr3.querySelector('[name=no][value="6"]').checked = false;
  fr3.querySelector('[name=no][value="4"]').checked = true;
  fr3.querySelector('[name=pref][value="2"]').checked = true;
  fr3.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 80));
  const rdIns = t.mock.calls.filter((c) => c[0] === "insert" && c[1] === "rest_day_rules").pop();
  check("salva folga fixa e não-pode separadas", rdIns && rdIns[2].length === 2 && rdIns[2].some((r) => r.kind === "FIXED_REST" && r.weekdays.includes(6)) && rdIns[2].some((r) => r.kind === "NO_REST" && r.weekdays.includes(4)));
  check("salva preferência separada", t.mock.calls.some((c) => c[0] === "insert" && c[1] === "employee_preferences"));
  t = await run(true, "#equipe");
  check("CSV com instruções e modelo", t.text().includes("Baixar planilha modelo") && t.text().includes("ponto e vírgula"));
  const fj = t.w.document.getElementById("f-job");
  check("jornada preenchida", fj.elements.hours.value === "8" && fj.elements.days.value === "5");
  fj.elements.hours.value = "6"; fj.elements.rmin.value = "1"; fj.elements.rmax.value = "2";
  fj.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 60));
  const cu = t.mock.calls.find((c) => c[0] === "update" && c[1] === "employment_contracts");
  check("salva jornada reduzida e híbrido", cu && cu[2].daily_minutes === 360 && cu[2].remote_days_min === 1 && cu[2].remote_days_max === 2);
  t = await run(true, "#equipe");
  const fj2 = t.w.document.getElementById("f-job");
  fj2.elements.rmin.value = "3"; fj2.elements.rmax.value = "1";
  fj2.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 60));
  check("recusa mínimo remoto > máximo", fj2.querySelector(".err").textContent.includes("mínimo"));
  const fesh = t.w.document.getElementById("f-esh");
  fesh.querySelector('[name=sh][value="s1"]').checked = true; fesh.querySelector('[name=sh][value="s2"]').checked = true;
  fesh.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 60));
  const alIns = t.mock.calls.find((c) => c[0] === "insert" && c[1] === "employee_allowed_shifts");
  check("salva rodízio da pessoa", alIns && alIns[2].length === 2);
  check("sem erros JS (equipe turnos)", !t.errors.length);

  t = await run(true, "#regras");
  check("regra de 11h na tela", t.text().includes("Descanso mínimo entre jornadas"));
  const fsun = t.w.document.getElementById("f-sun");
  check("opção de domingos com 'Iguais' marcado", fsun && fsun.querySelector('[name=pol][value="equal"]').checked && t.text().includes("Compensar mês a mês"));
  fsun.querySelector('[name=pol][value="rotate"]').checked = true;
  fsun.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 60));
  const su = t.mock.calls.find((c) => c[0] === "update" && c[1] === "establishments");
  check("salva divisão de domingos", su && su[2].sunday_policy === "rotate");
  const fr2 = t.w.document.getElementById("f-rule");
  fr2.elements.type.value = "MAX_WEEKLY_HOURS"; fr2.elements.type.dispatchEvent(new t.w.Event("change"));
  fr2.elements.value.value = "30"; fr2.elements.pos.value = "e:e1";
  fr2.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 80));
  const ri = t.mock.calls.find((c) => c[0] === "insert" && c[1] === "rule_versions");
  check("regra para uma pessoa", ri && ri[2].scope_employee_id === "e1" && ri[2].scope_job_position_id === null);
  t = await run(true, "#regras");
  t.w.document.getElementById("f-intern").dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 100));
  const ii = t.mock.calls.find((c) => c[0] === "insert" && c[1] === "rule_versions");
  check("atalho de estágio cria 6h/dia e 30h/semana", ii && ii[2].length === 2 && ii[2].every((r) => r.scope_employee_id === "e1") && ii[2].some((r) => r.params.hours === 30));
  check("atalho aprova as duas", t.mock.calls.filter((c) => c[0] === "rpc" && c[1] === "approve_rule_version").length === 2);
  t = await run(true, "#regras");
  check("regras: valor e vigência", t.text().includes("42h") && t.text().includes("16/12/2026"));
  check("regras: fundamento escapado", t.html().includes("EC 141 &lt;script&gt;"));
  check("regras: rascunho com aprovar", !!t.w.document.querySelector('[data-ap="r3"]'));
  check("dias de folga listados", t.text().includes("Não pode folgar") && t.text().includes("Sábado"));
  check("feriado listado", t.text().includes("Natal"));
  // nova regra menos protetiva sem fundamento: deve recusar no próprio formulário
  const fr = t.w.document.getElementById("f-rule");
  fr.elements.type.value = "MIN_REST_DAYS_PER_WEEK"; fr.elements.type.dispatchEvent(new t.w.Event("change"));
  fr.elements.value.value = "1"; fr.elements.from.value = "2027-01-01";
  fr.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 50));
  check("recusa regra fraca sem fundamento", fr.querySelector(".err").textContent.includes("fundamento") && !t.mock.calls.some((c) => c[0] === "insert" && c[1] === "rule_versions"));
  fr.elements.src.value = "CCT Comércio 2026, cláusula 9";
  fr.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 80));
  check("salva e aprova regra com fundamento", t.mock.calls.some((c) => c[0] === "insert" && c[1] === "rule_versions") && t.mock.calls.some((c) => c[0] === "rpc" && c[1] === "approve_rule_version"));
  t = await run(true, "#regras");
  const fd2 = t.w.document.getElementById("f-rdr");
  fd2.elements.kind.value = "FIXED_REST"; fd2.elements.target.value = "e:e1";
  fd2.querySelector('[name=wd][value="0"]').checked = true;
  fd2.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 80));
  const ins2 = t.mock.calls.find((c) => c[0] === "insert" && c[1] === "rest_day_rules");
  check("salva folga fixa da pessoa", ins2 && ins2[2].employee_id === "e1" && ins2[2].job_position_id === null && ins2[2].weekdays[0] === 0);
  t.w.document.getElementById("nat").click();
  await new Promise((r) => setTimeout(r, 80));
  const up = t.mock.calls.find((c) => c[0] === "insert" && c[1] === "holidays");
  check("importa feriados nacionais", up && up[2].length >= 10 && up[2].every((h) => h.closed === true));
  check("sem erros JS (regras)", !t.errors.length);

  // várias empresas no mesmo login
  t = await run(true, "#escalas", (db) => {
    db.tenant_memberships.push({ role: "owner", tenant_id: "t2", user_id: "u1", tenants: { name: "Padaria Dois" } });
    db.establishments.push({ id: "est2", tenant_id: "t2", name: "Loja Norte", timezone: "America/Sao_Paulo", week_start: 0, created_at: "2" });
  });
  const swc = t.w.document.getElementById("sw-company");
  check("seletor de empresas aparece", swc && swc.options.length === 2);
  swc.value = "t2"; swc.dispatchEvent(new t.w.Event("change"));
  await new Promise((r) => setTimeout(r, 80));
  check("troca de empresa", t.text().includes("Loja Norte") && t.w.document.getElementById("sw-company").value === "t2");
  t.w.location.hash = "nova-empresa";
  await new Promise((r) => setTimeout(r, 80));
  check("cadastrar outra empresa", t.text().includes("Cadastrar outra empresa") && t.text().includes("Voltar"));
  const fo = t.w.document.getElementById("f-onb");
  fo.elements.company.value = "Mercado Três"; fo.elements.est.value = "Loja Sul";
  fo.dispatchEvent(new t.w.Event("submit", { cancelable: true }));
  await new Promise((r) => setTimeout(r, 80));
  check("rpc create_company chamada", t.mock.calls.some((c) => c[0] === "rpc" && c[1] === "create_company" && c[2].p_company_name === "Mercado Três"));
  check("sem erros JS (empresas)", !t.errors.length);

  console.log(fails ? `${fails} falha(s)` : "TUDO OK");
  process.exit(fails ? 1 : 0);
})();
