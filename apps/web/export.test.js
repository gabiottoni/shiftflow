// Rodar: node apps/web/export.test.js apps/web /tmp/saida
// Gera Excel e PDF de verdade a partir de um modelo parecido com a escala real.
const fs = require("fs");
const path = require("path");
const ExcelJS = require("exceljs");
const { jsPDF } = require("jspdf");
require("jspdf-autotable");
const SF = require(path.resolve(process.argv[2], "export.js"));

const WD = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"];
const days = [];
for (let i = 0; i < 28; i++) {
  const d = new Date(2026, 11, 7 + i);
  days.push({ iso: d.toISOString().slice(0, 10), wd: WD[(d.getDay() + 6) % 7], dayNum: d.getDate(), isSunday: d.getDay() === 0 });
}
const people = [["Caixa", ["Beth Gama", "Geovana", "Naide", "Seminha", "Sol"]], ["Jardineiro", ["Gabriela", "Gustavo", "Miroca", "Sonia"]]];
const codes = ["M1", "M2", "T1"];
const groups = people.map(([pos, names], gi) => ({
  position: pos,
  rows: names.map((name, pi) => {
    const cells = days.map((d, di) => {
      if (name === "Naide" && di >= 9 && di <= 12) return { code: "A", kind: "ABSENCE" };
      if (di === 18) return { code: "H", kind: "HOLIDAY" };
      const rest = (di + pi * 2 + gi) % 7 >= 5;
      if (rest) {
        if (d.isSunday && pi === 0) return { code: "FF", kind: "FF" };
        if (d.wd === "sáb" && pi === 1) return { code: "FP", kind: "FP" };
        return { code: "F", kind: "REST", excess: name === "Seminha" && di < 7 };
      }
      if (name === "Sol" && di % 5 === 0) return { code: "HO", kind: "REMOTE" };
      if (name === "Gustavo" && di % 4 === 0) return { code: "N", kind: "NIGHT" };
      return { code: codes[(di + pi) % 3], kind: "WORK", tip: "Manhã 9h às 18h 09:00–18:00" };
    });
    return { name, cells, restCount: cells.filter((c) => ["REST", "FF", "FP"].includes(c.kind)).length,
      sundayOff: cells.filter((c, i) => days[i].isSunday && ["REST", "FF", "FP"].includes(c.kind)).length };
  }),
}));
const model = {
  title: "Escala de folgas · 07/12/2026 a 03/01/2027",
  company: "Mercado Bom Preço", unit: "Loja Centro", unitSlug: "loja-centro", periodSlug: "2026-12-07",
  periodLabel: "07/12/2026 a 03/01/2027", versionLabel: "Versão nº 3 (editada à mão)", versionNumber: 3,
  statusLabel: "Publicada v2 em 05/12/2026 10:30 · aprovada", generatedAt: "05/12/2026 10:45",
  days, groups,
  legend: [{ code: "M1", label: "Manhã 9h às 18h · 09:00–18:00", kind: "WORK" }, { code: "N", label: "Noite 22:00–06:00", kind: "NIGHT" },
    { code: "HO", label: "Home office (remoto)", kind: "REMOTE" }, { code: "F", label: "Folga", kind: "REST" },
    { code: "FF", label: "Folga fixa", kind: "FF" }, { code: "FP", label: "Folga preferida atendida", kind: "FP" },
    { code: "A", label: "Ausência (férias, afastamento)", kind: "ABSENCE" }, { code: "H", label: "Feriado (unidade fechada)", kind: "HOLIDAY" }],
  detail: groups.flatMap((g) => g.rows.flatMap((p) => p.cells.map((c, i) => ({
    name: p.name, position: g.position, date: days[i].iso.split("-").reverse().join("/"), weekday: days[i].wd,
    status: c.kind === "WORK" ? "Trabalho" : c.kind === "REST" ? "Folga" : c.kind, shift: c.kind === "WORK" ? c.code : "",
    start: c.kind === "WORK" ? `${days[i].iso.split("-").reverse().join("/")} 09:00` : "", end: c.kind === "WORK" ? `${days[i].iso.split("-").reverse().join("/")} 18:00` : "" })))),
  issues: [{ severity: "Aviso", message: "Seminha: 4 folga(s) na semana de 07/12/2026, 2 a mais do que o regime 5x2 pede." }, { severity: "Info", message: "Versão editada à mão." }],
};

(async () => {
  const out = process.argv[3] || "/tmp/export-out";
  fs.mkdirSync(out, { recursive: true });
  const buf = await SF.toXlsx(model, ExcelJS);
  fs.writeFileSync(path.join(out, SF.fileBase(model) + ".xlsx"), Buffer.from(buf));
  const doc = SF.toPdf(model, jsPDF);
  fs.writeFileSync(path.join(out, SF.fileBase(model) + ".pdf"), Buffer.from(doc.output("arraybuffer")));
  // relê o Excel para conferir
  const wb = new ExcelJS.Workbook();
  await wb.xlsx.load(buf);
  const ws = wb.getWorksheet("Escala");
  const ok = ws.getCell(7, 1).value === "Beth Gama" && wb.worksheets.map((w) => w.name).join() === "Escala,Detalhado,Ocorrências"
    && wb.getWorksheet("Detalhado").rowCount === 1 + 9 * 28;
  console.log(ok ? "EXPORT OK" : "EXPORT FALHOU", SF.fileBase(model));
  process.exit(ok ? 0 : 1);
})();
