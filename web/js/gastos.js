// Lo que entra: subir documentos, la cola de lecturas con IA, el registro de gastos y la ficha de cada uno.
import {
  $, CATEGORIAS, api, aviso, campo, centimos, confirmar, euros, fechaCorta, flujo, h, icono, nombreMes, numero,
  ocupado, paraCampo, pct, subir,
} from "./util.js";
import * as estado from "./estado.js";
import { abrirCamara } from "./camara.js";

// ── la cola de lecturas ──────────────────────────────────────────────
// La IA lee un documento cada vez (el servidor también hace cola). Quien quiera enterarse se apunta.

const cola = [];
let leyendo = null;
const oyentes = new Set();
const parciales = new Map();          // id → campos que la IA ya ha escrito (para quien abra la ficha a mitad)
const avisar = (ev) => oyentes.forEach((f) => f(ev));
export const oir = (f) => { oyentes.add(f); return () => oyentes.delete(f); };
let hechos = 0;  // leídos en esta tanda, para la barra de avance
let subiendo = null;  // nombre del documento que está pasando por el OCR
export const estadoCola = () => ({ leyendo, pendientes: cola.length, hechos, subiendo });

export function encolar(id) {
  if (leyendo === id || cola.includes(id)) return;
  cola.push(id);
  avisar({ tipo: "estado", id, estado: "pendiente" });
  procesar();
}

async function procesar() {
  if (leyendo !== null || !cola.length) return;
  leyendo = cola.shift();
  const id = leyendo;
  parciales.set(id, {});
  avisar({ tipo: "estado", id, estado: "leyendo" });
  let fin = null, fallo = null;
  try {
    fin = await flujo(`/api/gastos/${id}/leer`, {}, (ev) => {
      if (ev.tipo === "campo") parciales.get(id)[ev.campo] = ev.valor;
      if (ev.tipo === "aviso") aviso(ev.texto);
      avisar({ ...ev, id });
    });
  } catch (err) {
    fallo = err;
  }
  // Primero se libera la cola, para que quien pinte el «fin» ya no lo vea leyendo.
  parciales.delete(id);
  leyendo = null;
  hechos = cola.length ? hechos + 1 : 0;
  if (fallo) {
    avisar({ tipo: "error", id, mensaje: fallo.message });
    if (fallo.estado !== 409) aviso(`No se ha podido leer: ${fallo.message}`, { tipo: "error" });
  } else {
    avisar({ tipo: "fin", id, gasto: fin.gasto });
  }
  estado.contarPendientes();
  procesar();
}

/** Sube documentos (de la bandeja, del botón de la cabecera, de la cámara o soltados) y los pone a leer. */
export async function subirArchivos(archivos, { abrir = true } = {}) {
  const creados = [];
  for (const [i, archivo] of archivos.entries()) {
    aviso(archivos.length > 1 ? `Subiendo ${i + 1} de ${archivos.length}…` : "Subiendo y pasando el OCR…");
    subiendo = archivo.name || "la foto";
    avisar({ tipo: "subiendo" });
    try {
      const g = await subir("/api/gastos", archivo, archivo.name);
      creados.push(g);
      avisar({ tipo: "nuevo", gasto: g });
      if (g.estado === "pendiente") encolar(g.id);
    } catch (err) {
      aviso(`${archivo.name || "El documento"}: ${err.message}`, { tipo: "error" });
    } finally {
      subiendo = null;
      avisar({ tipo: "subiendo" });
    }
  }
  if (!creados.length) return;
  aviso(creados.length === 1 ? "Subido. La IA lo está leyendo." : `${creados.length} documentos subidos. La IA los lee uno a uno.`);
  estado.contarPendientes();
  if (abrir) location.hash = creados.length === 1 ? `#/gastos/${creados[0].id}` : "#/gastos";
}

// ── el registro ──────────────────────────────────────────────────────

const ESTADOS = { pendiente: "En cola", leyendo: "Leyendo", revisar: "Por revisar", confirmado: "Confirmado", error: "Sin leer" };
const ordenGasto = (a, b) => (b.fecha || "9999").localeCompare(a.fecha || "9999") || b.id - a.id;

export async function vistaGastos() {
  let { gastos } = await api("GET", "/api/gastos");
  for (const g of gastos) if (g.estado === "pendiente") encolar(g.id);
  let filtro = sessionStorage.getItem("sfactura:filtro-gastos") || "todos";
  let busca = "";

  const entrada = $("#archivos");
  const bandeja = h("section.bandeja", { "aria-labelledby": "bandeja-titulo" },
    h("div.bandeja-ico", null, icono("gasto")),
    h("div", null, h("h2#bandeja-titulo", null, "Sube tus facturas de gasto"),
      h("p", null, "Arrástralas aquí (PDF o fotos, varias a la vez) o hazles una foto. La IA saca el proveedor, el NIF, el IVA y el total, y comprueba que cuadran.")),
    h("div.acciones", null,
      h("button.boton.boton-principal", { type: "button", onclick: () => entrada.click() }, icono("subir"), "Subir archivos"),
      h("button.boton.boton-suave", { type: "button", onclick: () => abrirCamara() }, icono("camara"), "Hacer foto"),
      h("button.boton.boton-fantasma", { type: "button", onclick: gastoAMano }, "Escribirlo a mano")));
  bandeja.addEventListener("dragover", () => bandeja.classList.add("encima"));
  bandeja.addEventListener("dragleave", () => bandeja.classList.remove("encima"));
  bandeja.addEventListener("drop", () => bandeja.classList.remove("encima"));

  const lineaCola = h("p.cola", { role: "status", hidden: true });
  const pastillas = h("div.pastillas", { role: "group", "aria-label": "Filtrar" });
  for (const [k, t] of [["todos", "Todos"], ["revisar", "Por revisar"], ["confirmado", "Confirmados"]]) {
    pastillas.append(h("button", { type: "button", "aria-pressed": String(filtro === k), dataset: { filtro: k }, onclick: () => {
      filtro = k;
      sessionStorage.setItem("sfactura:filtro-gastos", k);
      pastillas.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.filtro === k)));
      pintar();
    } }, t));
  }
  const buscador = h("label.buscador", null, icono("buscar"), h("span.oculto", null, "Buscar gastos"),
    h("input.entrada", { type: "search", placeholder: "Buscar proveedor, NIF o concepto", oninput: (e) => { busca = e.target.value.toLowerCase(); pintar(); } }));
  const lista = h("div");

  function pintar() {
    const visibles = gastos.filter((g) => {
      if (filtro === "revisar" && g.estado === "confirmado") return false;
      if (filtro === "confirmado" && g.estado !== "confirmado") return false;
      if (busca && !`${g.proveedor} ${g.nif} ${g.concepto} ${g.numero} ${g.nombre}`.toLowerCase().includes(busca)) return false;
      return true;
    }).sort(ordenGasto);
    if (!gastos.length) {
      lista.replaceChildren(h("div.registro", null, h("div.vacio", null, h("h2", null, "Todavía no hay gastos"),
        h("p", null, "Empieza por el último tique que tengas a mano: hazle una foto o súbelo en PDF. En medio minuto lo tendrás leído."))));
      return;
    }
    if (!visibles.length) {
      lista.replaceChildren(h("div.registro", null, h("div.vacio", null, h("p", null, "Nada coincide con lo que buscas."))));
      return;
    }
    const reg = h("div.registro");
    let mes = null;
    for (const g of visibles) {
      const clave = g.fecha ? g.fecha.slice(0, 7) : "sin";
      if (clave !== mes) {
        mes = clave;
        const delMes = visibles.filter((x) => (x.fecha ? x.fecha.slice(0, 7) : "sin") === clave);
        const suma = delMes.reduce((s, x) => s + (Number(x.total) || 0), 0);
        reg.append(h("div.registro-mes", null,
          h("span", null, clave === "sin" ? "Sin fecha todavía" : `${nombreMes(Number(clave.slice(5)))} ${clave.slice(0, 4)}`),
          h("span.importe", null, euros(suma))));
      }
      reg.append(asiento(g));
    }
    lista.replaceChildren(reg);
  }

  function pintarCola() {
    const { leyendo: l, pendientes, hechos: listos, subiendo: sube } = estadoCola();
    const total = (l !== null ? 1 : 0) + pendientes;
    lineaCola.hidden = !total && !sube;
    if (!total) {
      if (sube) lineaCola.replaceChildren(h("span.girando", { "aria-hidden": "true" }), h("span", null, `Subiendo «${sube}» y pasando el OCR…`));
      return;
    }
    const g = gastos.find((x) => x.id === l);
    lineaCola.replaceChildren(h("span.girando", { "aria-hidden": "true" }),
      h("span", null, `La IA está leyendo ${g?.nombre ? `«${g.nombre}»` : "un documento"}`, pendientes ? ` · ${pendientes} en cola` : ""),
      h("span.progreso", { "aria-hidden": "true" }, h("i", { style: { width: `${Math.max(8, (100 * listos) / (listos + total))}%` } })));
  }

  const dejar = oir((ev) => {
    if (ev.tipo === "nuevo") gastos.unshift(ev.gasto);
    const g = gastos.find((x) => x.id === ev.id);
    if (g && ev.tipo === "estado") g.estado = ev.estado;
    if (g && ev.tipo === "error") g.estado = "pendiente";
    if (g && ev.tipo === "fin") Object.assign(g, ev.gasto);
    if (["nuevo", "estado", "fin", "error"].includes(ev.tipo)) pintar();
    if (["nuevo", "estado", "fin", "error", "subiendo"].includes(ev.tipo)) pintarCola();
  });
  pintar();
  pintarCola();

  const cabeza = h("div.vista-cabeza", null, h("div", null, h("h1", null, "Gastos"),
    h("p.sub", null, "Lo que entra: facturas y tiques de tus compras. Solo cuentan en el trimestre cuando los confirmas.")));
  return {
    nodo: h("div", null, cabeza, bandeja, lineaCola, h("div.herramientas", null, pastillas, buscador), lista),
    titulo: "Gastos", salir: dejar,
  };
}

function asiento(g) {
  const base = (g.bases || []).reduce((s, b) => s + Number(b.base || 0), 0);
  const cuota = (g.bases || []).reduce((s, b) => s + Number(b.cuota || 0), 0);
  const titulo = g.proveedor || g.nombre || "Gasto sin nombre";
  return h("a.asiento.entra", { href: `#/gastos/${g.id}` },
    h("span.fecha", null, g.fecha ? fechaCorta(g.fecha) : "—"),
    h("span.quien", null, h("b", null, titulo), h("small", null, [g.concepto, g.nif].filter(Boolean).join(" · ") || (g.estado === "leyendo" ? "Leyendo…" : g.nombre))),
    h("span.cat", null, CATEGORIAS[g.categoria] || ""),
    h("span.importe", null, g.total ? euros(g.total) : "—", g.total && cuota ? h("small", null, `IVA ${euros(cuota)}`) : base ? null : null),
    h(`span.estado.${g.estado}`, null, ESTADOS[g.estado] || g.estado));
}

async function gastoAMano() {
  try {
    const g = await api("POST", "/api/gastos/manual", {});
    location.hash = `#/gastos/${g.id}`;
  } catch (err) {
    aviso(err.message, { tipo: "error" });
  }
}

// ── la ficha de un gasto ─────────────────────────────────────────────

const CAMPOS = [
  ["proveedor", "Proveedor", "text", "organization"],
  ["nif", "NIF / CIF", "text"],
  ["numero", "N.º de factura", "text"],
  ["fecha", "Fecha", "date"],
  ["concepto", "Concepto", "text"],
];
const TIPOS = ["21", "10", "5", "4", "2", "0"];

export async function vistaGasto(id) {
  let g = await api("GET", `/api/gastos/${id}`);
  const controles = {};
  let campoActivo = null;
  let faseActual = null;
  let guardando = null;
  let pendienteGuardar = false;

  // — el papel —
  const visor = h("div.papel-visor", { "aria-label": "Documento original" });
  const nota = h("p.papel-nota");
  const paginas = [];
  function pintarPapel() {
    const doc = g.documento;
    if (!doc) {
      visor.replaceChildren(h("div.papel-sin", null, h("p", null, "Este gasto no tiene documento: lo has escrito a mano.")));
      return;
    }
    paginas.length = 0;
    const capa = [];
    for (let p = 0; p < Math.max(1, doc.paginas.length); p++) {
      const pag = h("div.papel-pagina", null,
        h("img", { src: `/api/archivos/${doc.id}/vista/${p}`, alt: `Página ${p + 1} del documento`, width: doc.paginas[p]?.ancho, height: doc.paginas[p]?.alto, loading: p ? "lazy" : "eager" }));
      paginas.push(pag);
      capa.push(pag);
    }
    // palabras tocables (para copiar al campo activo)
    for (const [t, p, x, y, w, hh] of doc.palabras) {
      const pag = paginas[p];
      if (!pag) continue;
      const caja = h("span.caja.palabra", { style: { left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${hh * 100}%` }, title: t });
      caja.addEventListener("mousedown", (e) => e.preventDefault());
      caja.addEventListener("click", () => copiarPalabra(t));
      pag.append(caja);
    }
    visor.replaceChildren(nota, ...capa);
    pintarCajas();
    pintarNota();
  }
  function pintarCajas() {
    visor.querySelectorAll(".caja.dato, .escaner").forEach((c) => c.remove());
    if (g.estado === "leyendo" || estadoCola().leyendo === g.id) paginas[0]?.append(h("div.escaner", { "aria-hidden": "true" }));
    const revisar = new Set(g.revisar || []);
    for (const [clave, cajas] of Object.entries(g.cajas || {})) {
      const raiz = clave.split(".")[0];
      for (const [p, x, y, w, hh] of cajas) {
        paginas[p]?.append(h(`span.caja.dato${revisar.has(raiz) ? ".revisar" : ""}${campoActivo && (clave === campoActivo || raiz === campoActivo) ? ".activa" : ""}`,
          { dataset: { campo: clave }, style: { left: `calc(${x * 100}% - 3px)`, top: `calc(${y * 100}% - 2px)`, width: `calc(${w * 100}% + 6px)`, height: `calc(${hh * 100}% + 4px)` } }));
      }
    }
  }
  function pintarNota() {
    const doc = g.documento;
    if (!doc) return;
    const etiqueta = campoActivo && (CAMPOS.find((c) => c[0] === campoActivo)?.[1] || { total: "Total", irpf: "IRPF" }[campoActivo] || "el importe");
    nota.replaceChildren(
      h("span", null, campoActivo ? `Toca una palabra del documento para copiarla en «${etiqueta}».` : (doc.origen === "pdf" ? "PDF con texto" : "Leído con OCR")),
      h("a.enlace", { href: `/api/archivos/${doc.id}`, download: "" }, "Original"));
    visor.classList.toggle("eligiendo", Boolean(campoActivo));
  }
  function copiarPalabra(t) {
    const el = document.activeElement;
    if (!el || !el.closest(".ficha-gasto") || el.tagName === "SELECT") return;
    if (el.classList.contains("num") || el.type === "date" || el.name === "nif") {
      if (el.type === "date") {
        const m = t.match(/(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})/);
        if (m) el.value = `${m[3].length === 2 ? "20" + m[3] : m[3]}-${m[2].padStart(2, "0")}-${m[1].padStart(2, "0")}`;
      } else el.value = t.replace(/[€:]/g, "");
    } else {
      el.value = el.value && el.selectionStart === el.value.length && el.dataset.copiado ? `${el.value} ${t}` : t;
      el.dataset.copiado = "1";
    }
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }

  // — la ficha —
  const fase = h("div.fase", { role: "status", hidden: true });
  const form = h("form.ficha-cuerpo", { novalidate: true, onsubmit: (e) => e.preventDefault() });
  for (const [clave, texto, tipo, auto] of CAMPOS) {
    controles[clave] = h("input.entrada", { name: clave, type: tipo, autocomplete: auto || "off", spellcheck: clave === "concepto", maxlength: 120 });
  }
  controles.nif.classList.add("mono");
  controles.categoria = h("select.entrada", { name: "categoria" }, Object.entries(CATEGORIAS).map(([k, t]) => h("option", { value: k }, t)));
  controles.irpf = h("input.entrada.num", { name: "irpf", inputmode: "decimal", autocomplete: "off" });
  controles.total = h("input.entrada.num", { name: "total", inputmode: "decimal", autocomplete: "off" });
  const cuerpoIva = h("tbody");
  const cuadre = h("p.cuadre", { role: "status" });
  controles.deducible = h("input.entrada.num", { name: "deducible", type: "number", min: 0, max: 100, step: 1 });
  controles.deducir_iva = h("input", { name: "deducir_iva", type: "checkbox" });
  const duplicado = h("div.banda.revisar", { hidden: true });

  const envoltorio = {};
  const conEnvoltorio = (clave, texto, ayuda) => (envoltorio[clave] = campo(texto, controles[clave], ayuda));
  form.append(
    duplicado,
    conEnvoltorio("proveedor", "Proveedor"),
    h("div.rejilla-2", null, conEnvoltorio("nif", "NIF / CIF"), conEnvoltorio("numero", "N.º de factura")),
    h("div.rejilla-2", null, conEnvoltorio("fecha", "Fecha de la factura"), conEnvoltorio("categoria", "Categoría")),
    conEnvoltorio("concepto", "Concepto"),
    (envoltorio.bases = h("div.campo", null, h("span.campo-etq", null, "IVA"),
      h("table.tabla-iva", null, h("thead", null, h("tr", null, h("th", null, "Base imponible"), h("th", null, "Tipo"), h("th", null, "Cuota"), h("th"))), cuerpoIva),
      h("button.enlace", { type: "button", style: { "justify-self": "start", "font-size": "var(--t-s)" }, onclick: () => { anadirBase({ base: "", tipo: "21", cuota: "" }); } }, "+ Otro tipo de IVA"))),
    h("div.rejilla-2", null, conEnvoltorio("irpf", "Retención de IRPF (€)"), conEnvoltorio("total", "Total de la factura (€)")),
    cuadre,
    h("details.desplegable", null, h("summary", null, "Deducción"),
      h("div", null,
        h("label.casilla", null, controles.deducir_iva, h("span", null, "Deducir el IVA de este gasto",
          h("small", { style: { display: "block", color: "var(--tinta-3)" } }, "En un tique (factura simplificada) solo se puede si lleva tu NIF y tus datos."))),
        campo("Parte que es de la actividad (%)", controles.deducible, "Por ejemplo, 50 % si el coche o el móvil también son para uso personal."))));

  function anadirBase(b) {
    const base = h("input.entrada.num", { inputmode: "decimal", "aria-label": "Base imponible", value: paraCampo(b.base) });
    const tipo = h("select.entrada", { "aria-label": "Tipo de IVA" }, TIPOS.map((t) => h("option", { value: t, selected: String(Number(b.tipo)) === t }, `${pct(t)} %`)));
    const cuota = h("input.entrada.num", { inputmode: "decimal", "aria-label": "Cuota de IVA", value: paraCampo(b.cuota) });
    const quitar = h("button.boton.boton-fantasma.boton-icono", { type: "button", "aria-label": "Quitar este tipo de IVA", onclick: () => { tr.remove(); cambio(); } }, icono("cerrar", "peq"));
    const tr = h("tr", null, h("td", null, base), h("td", { style: { width: "92px" } }, tipo), h("td", null, cuota), h("td", null, quitar));
    const recalcular = () => {
      const n = numero(base.value);
      if (!Number.isNaN(n)) cuota.value = paraCampo(centimos(n * Number(tipo.value) / 100).toFixed(2));
    };
    base.addEventListener("change", recalcular);
    tipo.addEventListener("change", recalcular);
    [base, cuota].forEach((el, i) => el.addEventListener("focus", () => activar(`bases.${[...cuerpoIva.children].indexOf(tr)}.${i ? "cuota" : "base"}`)));
    cuerpoIva.append(tr);
    return tr;
  }

  function leerForm() {
    const d = {};
    for (const [clave] of CAMPOS) d[clave] = controles[clave].value.trim();
    d.categoria = controles.categoria.value;
    d.irpf = numero(controles.irpf.value) || 0;
    d.total = controles.total.value.trim() === "" ? "" : numero(controles.total.value);
    d.deducible = Number(controles.deducible.value || 100);
    d.deducir_iva = controles.deducir_iva.checked;
    d.bases = [...cuerpoIva.children].map((tr) => {
      const [b, t, c] = tr.querySelectorAll("input, select");
      return { base: numero(b.value), tipo: t.value, cuota: numero(c.value) };
    }).filter((b) => !Number.isNaN(b.base));
    return d;
  }

  function pintarCuadre() {
    const d = leerForm();
    const suma = centimos(d.bases.reduce((s, b) => s + b.base + (Number.isNaN(b.cuota) ? 0 : b.cuota), 0) - d.irpf);
    const total = Number(d.total);
    if (!d.bases.length || d.total === "" || Number.isNaN(total)) {
      cuadre.className = "cuadre";
      cuadre.replaceChildren(icono("aviso"), h("span", null, "Falta el total o el IVA para comprobar que cuadra."));
    } else if (Math.abs(suma - total) <= 0.02 * d.bases.length) {
      cuadre.className = "cuadre bien";
      cuadre.replaceChildren(icono("hecho"), h("span", null, "Cuadra: base + IVA − IRPF = total"), h("span.mono", null, euros(total)));
    } else {
      cuadre.className = "cuadre mal";
      cuadre.replaceChildren(icono("aviso"), h("span", null, `No cuadra: base + IVA − IRPF da ${euros(suma)}`), h("span.mono", null, `≠ ${euros(total)}`));
    }
  }

  function rellenar(datos) {
    for (const [clave] of CAMPOS) controles[clave].value = datos[clave] ?? "";
    controles.categoria.value = datos.categoria || "otros";
    controles.irpf.value = Number(datos.irpf) ? paraCampo(datos.irpf) : "";
    controles.total.value = paraCampo(datos.total);
    controles.deducible.value = datos.deducible ?? 100;
    controles.deducir_iva.checked = datos.deducir_iva !== false;
    cuerpoIva.replaceChildren();
    (datos.bases?.length ? datos.bases : [{ base: "", tipo: "21", cuota: "" }]).forEach(anadirBase);
    marcarRevisar();
    pintarCuadre();
  }
  function marcarRevisar() {
    const revisar = new Set(g.revisar || []);
    for (const [clave, el] of Object.entries(envoltorio)) el.classList.toggle("revisar", revisar.has(clave) && g.estado !== "confirmado");
  }

  function activar(clave) {
    campoActivo = clave;
    pintarCajas();
    pintarNota();
    const caja = visor.querySelector(".caja.dato.activa");
    if (caja) caja.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
  for (const clave of ["proveedor", "nif", "numero", "fecha", "concepto", "irpf", "total"]) {
    controles[clave].addEventListener("focus", () => activar(clave));
  }
  form.addEventListener("focusout", (e) => {
    if (!e.relatedTarget || !form.contains(e.relatedTarget)) setTimeout(() => { if (!form.contains(document.activeElement)) { campoActivo = null; pintarCajas(); pintarNota(); } }, 150);
  });

  // — guardar solo —
  const guardado = h("small", { style: { color: "var(--tinta-3)" }, role: "status" });
  function cambio(e) {
    const nombre = e?.target?.name || (e?.target?.closest?.(".tabla-iva") ? "bases" : null);
    if (nombre && g.revisar?.includes(nombre)) {
      g.revisar = g.revisar.filter((c) => c !== nombre);
      marcarRevisar();
    }
    pintarCuadre();
    clearTimeout(guardando);
    pendienteGuardar = true;
    guardado.textContent = "Sin guardar";
    guardando = setTimeout(() => guardar(), 700);
  }
  async function guardar(extra = {}) {
    clearTimeout(guardando);
    pendienteGuardar = false;
    const datos = leerForm();
    if (datos.total === "" || Number.isNaN(datos.total)) delete datos.total;
    try {
      const nuevo = await api("PUT", `/api/gastos/${g.id}`, { datos, revisar: g.revisar || [], ...extra });
      g = { ...g, ...nuevo };
      guardado.textContent = "Guardado";
      pintarEstado();
      return true;
    } catch (err) {
      guardado.textContent = "";
      aviso(err.message, { tipo: "error" });
      return false;
    }
  }
  form.addEventListener("input", (e) => { if (e.target.matches("input:not([type=checkbox])")) cambio(e); });
  form.addEventListener("change", cambio);

  // — acciones —
  const botonConfirmar = h("button.boton.boton-principal", { type: "button" });
  const botonLeer = h("button.boton.boton-suave", { type: "button", hidden: true, onclick: () => { encolar(g.id); pintarEstado(); } }, icono("girar"), "Volver a leer");
  const botonBorrar = h("button.boton.boton-fantasma", { type: "button", onclick: borrar }, icono("papelera"), "Borrar");
  botonConfirmar.addEventListener("click", () => ocupado(botonConfirmar, async () => {
    const confirmado = g.estado === "confirmado";
    if (await guardar({ confirmar: !confirmado })) {
      aviso(confirmado ? "Vuelve a estar por revisar." : "Confirmado: ya cuenta en el trimestre.");
      estado.contarPendientes();
      if (!confirmado) siguientePorRevisar();
    }
  }));
  async function siguientePorRevisar() {
    const { gastos } = await api("GET", "/api/gastos");
    const otro = gastos.filter((x) => x.estado === "revisar" && x.id !== g.id).sort(ordenGasto)[0];
    if (otro) aviso(`Te queda por revisar «${otro.proveedor || otro.nombre}».`, { accion: { texto: "Abrirlo", hacer: () => { location.hash = `#/gastos/${otro.id}`; } } });
  }
  async function borrar() {
    if (!await confirmar({ titulo: "¿Borrar este gasto?", texto: "Se borran sus datos y el documento original. No se puede deshacer.", boton: "Borrar gasto" })) return;
    try {
      await api("DELETE", `/api/gastos/${g.id}`);
      aviso("Gasto borrado.");
      estado.contarPendientes();
      location.hash = "#/gastos";
    } catch (err) { aviso(err.message, { tipo: "error" }); }
  }

  const titulo = h("div.titulo");
  const etiquetaEstado = h("span.estado");
  function pintarEstado() {
    const enCola = estadoCola().leyendo === g.id || g.estado === "leyendo";
    const esperando = !enCola && g.estado === "pendiente";
    titulo.replaceChildren(h("b", null, g.proveedor || g.nombre || "Gasto"), h("small", null, g.nombre && g.documento ? g.nombre : "Escrito a mano"));
    const est = enCola ? "leyendo" : g.estado;
    etiquetaEstado.className = `estado ${est}`;
    etiquetaEstado.textContent = ESTADOS[est];
    botonConfirmar.replaceChildren(g.estado === "confirmado" ? "Volver a revisar" : h("span", null, icono("hecho")), g.estado === "confirmado" ? "" : "Confirmar gasto");
    botonConfirmar.classList.toggle("boton-principal", g.estado !== "confirmado");
    botonConfirmar.classList.toggle("boton-suave", g.estado === "confirmado");
    botonConfirmar.disabled = enCola || esperando;
    botonLeer.hidden = !g.documento || enCola || esperando || g.estado === "confirmado";
    form.querySelectorAll("input, select, button").forEach((el) => { el.disabled = enCola; });
    const conocido = g.estado !== "confirmado" && (g.rapido || g.recordado);
    fase.hidden = !(enCola || esperando || g.sin_ia || g.estado === "error" || conocido);
    fase.classList.toggle("conocido", Boolean(conocido) && !enCola && !esperando && !g.sin_ia && g.estado !== "error");
    if (enCola && faseActual === "memoria") fase.replaceChildren(h("span.girando"), h("span", null, "Ya conozco a este proveedor: lo leo sin esperar a la IA…"));
    else if (enCola) fase.replaceChildren(h("span.girando"), h("span", null, "La IA está leyendo el documento. Los datos van apareciendo según los encuentra."));
    else if (esperando) fase.replaceChildren(h("span.girando"), h("span", null, "En cola: la IA lo leerá en cuanto acabe con el anterior."));
    else if (g.estado === "error") fase.replaceChildren(icono("aviso"), h("span", null, g.error || "No se ha podido leer. Rellénalo a mano."));
    else if (g.sin_ia) fase.replaceChildren(icono("aviso"), h("span", null, "La IA no estaba disponible: he sacado del texto lo que he podido. Revísalo o vuelve a leerlo."));
    else if (g.rapido) fase.replaceChildren(icono("hecho"), h("span", null, "Leído al momento, sin la IA: ya conocía a este proveedor y todo cuadra. Nombre, categoría y parte deducible, como la última vez."));
    else if (g.recordado) fase.replaceChildren(icono("hecho"), h("span", null, "Proveedor conocido: nombre, categoría y parte deducible, como la última vez."));
    duplicado.hidden = !g.duplicado;
    if (g.duplicado) duplicado.replaceChildren(icono("aviso"), h("span", null, `Ya tienes un gasto de ${g.duplicado.proveedor} con este número.`),
      h("a.boton.boton-suave.boton-peq", { href: `#/gastos/${g.duplicado.id}` }, "Verlo"));
    pintarCajas();
    marcarRevisar();
  }

  // — en directo, mientras lee la IA —
  const MAPA = { proveedor: "proveedor", nif: "nif", numero: "numero", fecha: "fecha", concepto: "concepto", categoria: "categoria", total: "total", irpf: "irpf" };
  const ponerParcial = (campoIa, valor) => {
    if (campoIa === "bases" && Array.isArray(valor)) {
      cuerpoIva.replaceChildren();
      valor.forEach(anadirBase);
      pintarCuadre();
      return;
    }
    const clave = MAPA[campoIa];
    if (!clave) return;
    const el = controles[clave];
    el.value = clave === "total" || clave === "irpf" ? (Number(valor) ? paraCampo(valor) : "") : valor;
    const env = envoltorio[clave];
    env?.classList.add("escribiendo");
    setTimeout(() => env?.classList.remove("escribiendo"), 700);
    if (clave === "proveedor") titulo.querySelector("b").textContent = valor;
    pintarCuadre();
  };
  const dejar = oir((ev) => {
    if (ev.id !== g.id) return;
    if (ev.tipo === "estado") { g.estado = ev.estado; pintarEstado(); }
    if (ev.tipo === "cola") fase.replaceChildren(h("span.girando"), h("span", null, ev.puesto ? `Esperando turno de la IA (hay ${ev.puesto} delante)…` : "Empezando a leer…"));
    if (ev.tipo === "fase") { faseActual = ev.fase; pintarEstado(); }
    if (ev.tipo === "campo") ponerParcial(ev.campo, ev.valor);
    if (ev.tipo === "fin") {
      g = ev.gasto;
      rellenar(g);
      pintarEstado();
      const n = (g.revisar || []).length;
      aviso(n ? `Leído. Revisa ${n === 1 ? "el campo marcado" : `los ${n} campos marcados`} y confírmalo.` : "Leído y cuadra. Compruébalo y confírmalo.");
    }
    if (ev.tipo === "error") { g.estado = "pendiente"; pintarEstado(); }
  });

  const ficha = h("section.ficha-gasto", { "aria-label": "Datos del gasto" },
    h("header", null, h("span.entra-punto", { "aria-hidden": "true" }), titulo, etiquetaEstado),
    fase, form,
    h("div.ficha-pie", null, botonConfirmar, botonLeer, guardado, h("div.derecha", null, botonBorrar)));

  rellenar({ ...g, ...(parciales.get(g.id) || {}) });
  if (g.estado === "pendiente") encolar(g.id);
  pintarPapel();
  pintarEstado();

  const nodo = h("div", null,
    h("a.volver", { href: "#/gastos" }, icono("atras"), "Gastos"),
    h("div.lectura", null, visor, ficha));
  return {
    nodo, titulo: g.proveedor || "Gasto",
    salir: () => { dejar(); if (pendienteGuardar) guardar(); },
  };
}
