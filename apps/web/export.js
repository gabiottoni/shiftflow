/* Exportação da escala para Excel (.xlsx) e PDF.
 * Não depende da tela: recebe um "modelo" já montado e as bibliotecas (ExcelJS, jsPDF),
 * o que permite testar gerando arquivos de verdade no Node. */
(function (root) {
  "use strict";

  // cores pensadas para impressão (fundo claro)
  const STYLE = {
    WORK: { fill: "F4EFED", font: "4A4340" },
    NIGHT: { fill: "2B2350", font: "FFFFFF" },
    REMOTE: { fill: "FFFFFF", font: "0D7680" },
    REST: { fill: "0D7680", font: "FFFFFF" },
    FF: { fill: "08545B", font: "FFFFFF" },
    FP: { fill: "3E9AA3", font: "FFFFFF" },
    ABSENCE: { fill: "F6CFDB", font: "990F3D" },
    HOLIDAY: { fill: "FFE3DC", font: "1A1817" },
    OFF: { fill: "FFFFFF", font: "B3A8A2" },
  };
  const CLARET = "990F3D";
  const hex2rgb = (h) => [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
  const fileBase = (m) => `escala-${m.unitSlug}-${m.periodSlug}-v${m.versionNumber}`;

  // ------------------------------------------------------------------ Excel
  async function toXlsx(model, ExcelJS) {
    const wb = new ExcelJS.Workbook();
    wb.creator = "ShiftFlow";
    wb.created = new Date();
    const n = model.days.length;

    // aba 1: escala em grade
    const ws = wb.addWorksheet("Escala", {
      pageSetup: { orientation: "landscape", paperSize: 9, fitToPage: true, fitToWidth: 1, fitToHeight: 0,
        margins: { left: 0.3, right: 0.3, top: 0.4, bottom: 0.4, header: 0.2, footer: 0.2 } },
      views: [{ state: "frozen", xSplit: 1, ySplit: 5 }],
    });
    ws.getColumn(1).width = 24;
    for (let i = 0; i < n; i++) ws.getColumn(i + 2).width = 4.6;
    ws.getColumn(n + 2).width = 7;
    ws.getColumn(n + 3).width = 7;

    ws.mergeCells(1, 1, 1, n + 3);
    ws.getCell(1, 1).value = model.title;
    ws.getCell(1, 1).font = { bold: true, size: 14 };
    ws.mergeCells(2, 1, 2, n + 3);
    ws.getCell(2, 1).value = `${model.company} · ${model.unit} · ${model.periodLabel} · ${model.versionLabel}`;
    ws.getCell(2, 1).font = { size: 10, color: { argb: "FF6B625E" } };
    ws.mergeCells(3, 1, 3, n + 3);
    ws.getCell(3, 1).value = model.statusLabel;
    ws.getCell(3, 1).font = { size: 10, italic: true, color: { argb: "FF6B625E" } };

    const h1 = ws.getRow(4), h2 = ws.getRow(5);
    h1.getCell(1).value = "";
    h2.getCell(1).value = "Pessoa";
    model.days.forEach((d, i) => {
      h1.getCell(i + 2).value = d.wd;
      h2.getCell(i + 2).value = d.dayNum;
      [h1, h2].forEach((r) => {
        const c = r.getCell(i + 2);
        c.alignment = { horizontal: "center" };
        c.font = { bold: d.isSunday, size: 9, color: { argb: d.isSunday ? "FF" + CLARET : "FF6B625E" } };
      });
    });
    h2.getCell(n + 2).value = "Folgas";
    h2.getCell(n + 3).value = "Dom. folga";
    [h1, h2].forEach((r) => { r.getCell(1).font = { bold: true, size: 9 }; });
    [n + 2, n + 3].forEach((c) => { h2.getCell(c).font = { bold: true, size: 8 }; h2.getCell(c).alignment = { horizontal: "center", wrapText: true }; });
    h2.height = 24;

    let r = 6;
    for (const g of model.groups) {
      ws.mergeCells(r, 1, r, n + 3);
      const gc = ws.getCell(r, 1);
      gc.value = g.position;
      gc.font = { bold: true, size: 10, color: { argb: "FF6B625E" } };
      r++;
      for (const p of g.rows) {
        const row = ws.getRow(r);
        row.getCell(1).value = p.name;
        row.getCell(1).font = { size: 10 };
        p.cells.forEach((cell, i) => {
          const c = row.getCell(i + 2);
          const st = STYLE[cell.kind] || STYLE.OFF;
          c.value = cell.code;
          c.alignment = { horizontal: "center", vertical: "middle" };
          c.font = { bold: true, size: 9, color: { argb: "FF" + st.font } };
          c.fill = { type: "pattern", pattern: "solid", fgColor: { argb: "FF" + st.fill } };
          const edge = cell.excess ? { style: "medium", color: { argb: "FF" + CLARET } } : { style: "thin", color: { argb: "FFFFFFFF" } };
          c.border = { top: edge, left: edge, bottom: edge, right: edge };
          if (cell.kind === "REMOTE") c.border = { top: { style: "dashed", color: { argb: "FF0D7680" } }, left: { style: "dashed", color: { argb: "FF0D7680" } }, bottom: { style: "dashed", color: { argb: "FF0D7680" } }, right: { style: "dashed", color: { argb: "FF0D7680" } } };
          if (cell.tip) c.note = cell.tip;
        });
        row.getCell(n + 2).value = p.restCount;
        row.getCell(n + 3).value = p.sundayOff;
        [n + 2, n + 3].forEach((cc) => { row.getCell(cc).alignment = { horizontal: "center" }; });
        row.height = 18;
        r++;
      }
    }
    r++;
    ws.getCell(r, 1).value = "Legenda";
    ws.getCell(r, 1).font = { bold: true };
    r++;
    for (const l of model.legend) {
      const c = ws.getCell(r, 2);
      const st = STYLE[l.kind] || STYLE.WORK;
      c.value = l.code;
      c.alignment = { horizontal: "center" };
      c.font = { bold: true, size: 9, color: { argb: "FF" + st.font } };
      c.fill = { type: "pattern", pattern: "solid", fgColor: { argb: "FF" + st.fill } };
      ws.mergeCells(r, 3, r, Math.min(n + 3, 14));
      ws.getCell(r, 3).value = l.label;
      ws.getCell(r, 3).font = { size: 9 };
      r++;
    }
    ws.headerFooter.oddFooter = `&L${model.unit} · ${model.periodLabel}&CPágina &P de &N&RGerado pelo ShiftFlow em ${model.generatedAt}`;

    // aba 2: detalhado (uma linha por pessoa e dia), bom para filtrar e conferir horários
    const wd = wb.addWorksheet("Detalhado", { views: [{ state: "frozen", ySplit: 1 }] });
    wd.columns = [
      { header: "Pessoa", key: "name", width: 24 }, { header: "Função", key: "position", width: 16 },
      { header: "Data", key: "date", width: 11 }, { header: "Dia", key: "weekday", width: 6 },
      { header: "Situação", key: "status", width: 22 }, { header: "Turno", key: "shift", width: 22 },
      { header: "Entrada", key: "start", width: 16 }, { header: "Saída", key: "end", width: 16 },
    ];
    wd.getRow(1).font = { bold: true };
    model.detail.forEach((d) => wd.addRow(d));
    wd.autoFilter = { from: "A1", to: "H1" };

    // aba 3: ocorrências do validador
    const wo = wb.addWorksheet("Ocorrências");
    wo.columns = [{ header: "Tipo", key: "severity", width: 10 }, { header: "Ocorrência", key: "message", width: 120 }];
    wo.getRow(1).font = { bold: true };
    model.issues.forEach((i) => wo.addRow(i));
    wo.getColumn(2).alignment = { wrapText: true, vertical: "top" };

    return wb.xlsx.writeBuffer();
  }

  // ------------------------------------------------------------------ PDF
  function toPdf(model, jsPDF) {
    const n = model.days.length;
    const format = n > 31 ? "a3" : "a4";
    const doc = new jsPDF({ orientation: "landscape", unit: "mm", format });
    const W = doc.internal.pageSize.getWidth();
    doc.setFont("helvetica", "bold");
    doc.setFontSize(14);
    doc.text(model.title, 10, 12);
    doc.setFont("helvetica", "normal");
    doc.setFontSize(9);
    doc.setTextColor(107, 98, 94);
    doc.text(`${model.company} · ${model.unit} · ${model.periodLabel} · ${model.versionLabel}`, 10, 17.5);
    doc.text(model.statusLabel, 10, 22);
    doc.setTextColor(0, 0, 0);

    const head = [
      [{ content: "Pessoa", rowSpan: 2, styles: { valign: "bottom", halign: "left" } },
        ...model.days.map((d) => ({ content: d.wd, styles: { textColor: d.isSunday ? hex2rgb(CLARET) : [107, 98, 94] } })),
        { content: "Folgas", rowSpan: 2, styles: { valign: "bottom" } }, { content: "Dom.\nfolga", rowSpan: 2, styles: { valign: "bottom" } }],
      model.days.map((d) => ({ content: String(d.dayNum), styles: { textColor: d.isSunday ? hex2rgb(CLARET) : [107, 98, 94] } })),
    ];
    const body = [];
    const meta = [];
    for (const g of model.groups) {
      body.push([{ content: g.position, colSpan: n + 3, styles: { fontStyle: "bold", textColor: [107, 98, 94], fillColor: [255, 255, 255], halign: "left" } }]);
      meta.push(null);
      for (const p of g.rows) {
        body.push([p.name, ...p.cells.map((c) => c.code), String(p.restCount), String(p.sundayOff)]);
        meta.push(p.cells);
      }
    }
    const nameW = 34, totW = 10;
    const dayW = Math.max(5, (W - 20 - nameW - 2 * totW) / n);
    const colStyles = { 0: { cellWidth: nameW, halign: "left" } };
    for (let i = 1; i <= n; i++) colStyles[i] = { cellWidth: dayW };
    colStyles[n + 1] = { cellWidth: totW };
    colStyles[n + 2] = { cellWidth: totW };

    doc.autoTable({
      startY: 26, head, body, theme: "plain", margin: { left: 10, right: 10, bottom: 14 },
      styles: { fontSize: n > 31 ? 6.5 : 7, halign: "center", valign: "middle", cellPadding: 0.8, lineWidth: 0.2, lineColor: [255, 255, 255] },
      headStyles: { fontStyle: "bold", fontSize: 7, fillColor: [255, 255, 255] },
      columnStyles: colStyles,
      didParseCell: (data) => {
        if (data.section !== "body") return;
        const cells = meta[data.row.index];
        if (!cells || data.column.index < 1 || data.column.index > n) return;
        const c = cells[data.column.index - 1];
        const st = STYLE[c.kind] || STYLE.OFF;
        data.cell.styles.fillColor = hex2rgb(st.fill);
        data.cell.styles.textColor = hex2rgb(st.font);
        data.cell.styles.fontStyle = "bold";
        if (c.excess) { data.cell.styles.lineColor = hex2rgb(CLARET); data.cell.styles.lineWidth = 0.6; }
        if (c.kind === "REMOTE") { data.cell.styles.lineColor = hex2rgb("0D7680"); data.cell.styles.lineWidth = 0.4; }
      },
    });

    // legenda
    let y = doc.lastAutoTable.finalY + 6;
    if (y > doc.internal.pageSize.getHeight() - 30) { doc.addPage(); y = 15; }
    doc.setFontSize(8);
    doc.setFont("helvetica", "bold");
    doc.text("Legenda", 10, y);
    doc.setFont("helvetica", "normal");
    let x = 10;
    y += 4.5;
    for (const l of model.legend) {
      const st = STYLE[l.kind] || STYLE.WORK;
      const label = `${l.label}`;
      const w = 8 + doc.getTextWidth(label) + 6;
      if (x + w > W - 10) { x = 10; y += 6; }
      doc.setFillColor(...hex2rgb(st.fill));
      doc.setDrawColor(200, 200, 200);
      doc.rect(x, y - 3.4, 7, 4.6, "FD");
      doc.setTextColor(...hex2rgb(st.font));
      doc.setFont("helvetica", "bold");
      doc.text(l.code, x + 3.5, y, { align: "center" });
      doc.setFont("helvetica", "normal");
      doc.setTextColor(0, 0, 0);
      doc.text(label, x + 8.5, y);
      x += w;
    }

    // rodapé em todas as páginas
    const pages = doc.getNumberOfPages();
    for (let i = 1; i <= pages; i++) {
      doc.setPage(i);
      doc.setFontSize(7);
      doc.setTextColor(140, 130, 126);
      const H = doc.internal.pageSize.getHeight();
      doc.text(`Gerado pelo ShiftFlow em ${model.generatedAt}`, 10, H - 6);
      doc.text(`Página ${i} de ${pages}`, W - 10, H - 6, { align: "right" });
    }
    return doc;
  }

  const api = { toXlsx, toPdf, fileBase, STYLE };
  root.SFExport = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
