// Utilidades sin dependencias: crear nodos, hablar con la API, formatos y avisos.

export const $ = (sel, raiz = document) => raiz.querySelector(sel);
export const $$ = (sel, raiz = document) => [...raiz.querySelectorAll(sel)];

/** h("button.boton#id", {type: "button", onclick}, "texto", nodo…) */
export function h(etiqueta, attrs, ...hijos) {
  const etiq = etiqueta.match(/^[a-z0-9]*/i)[0];
  const el = document.createElement(etiq || "div");
  const clases = [];
  for (const [, tipo, nombre] of etiqueta.slice(etiq.length).matchAll(/([#.])([\w-]+)/g)) {
    if (tipo === "#") el.id = nombre; else clases.push(nombre);
  }
  if (clases.length) el.className = clases.join(" ");
  if (attrs && (typeof attrs !== "object" || attrs instanceof Node || Array.isArray(attrs))) {
    hijos.unshift(attrs);
    attrs = null;
  }
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k === "style") for (const [p, val] of Object.entries(v)) el.style.setProperty(p, val);
    else if (k in el && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const hijo of hijos.flat()) {
    if (hijo === null || hijo === undefined || hijo === false) continue;
    el.append(hijo instanceof Node ? hijo : document.createTextNode(String(hijo)));
  }
  return el;
}

// Iconos propios: trazo de 1,6 sobre 24×24, todos del mismo grosor
const TRAZOS = {
  trimestre: '<path d="M4 12h16"/><path d="M7 12V7M11 12V5M15 12V9"/><path d="M9 12v4M13 12v6M17 12v3"/>',
  gasto: '<path d="M6 3h12v18l-2-1.5-2 1.5-2-1.5-2 1.5-2-1.5L6 21z"/><path d="M9 8h6M9 12h6M9 16h3"/>',
  factura: '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5"/><path d="M10 13h6M10 17h6"/>',
  clientes: '<circle cx="9" cy="8.5" r="3.2"/><path d="M3.5 19.5c.8-3 3-4.6 5.5-4.6s4.7 1.6 5.5 4.6"/><path d="M15.5 5.6a3 3 0 0 1 0 5.8M17.5 15.2c1.4.6 2.4 2 2.9 4.3"/>',
  ajustes: '<circle cx="12" cy="12" r="3"/><path d="M12 3v2.5M12 18.5V21M3 12h2.5M18.5 12H21M5.6 5.6l1.8 1.8M16.6 16.6l1.8 1.8M5.6 18.4l1.8-1.8M16.6 7.4l1.8-1.8"/>',
  camara: '<path d="M4 8h3l1.6-2.5h6.8L17 8h3v11H4z"/><circle cx="12" cy="13.2" r="3.6"/>',
  subir: '<path d="M12 16V4M7 9l5-5 5 5"/><path d="M4 15v5h16v-5"/>',
  mas: '<path d="M12 5v14M5 12h14"/>',
  lapiz: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
  papelera: '<path d="M5 7h14M10 11v6M14 11v6M7 7l1 12h8l1-12M9 7V4h6v3"/>',
  descargar: '<path d="M12 4v12M7 11l5 5 5-5"/><path d="M4 20h16"/>',
  copiar: '<rect x="8.5" y="8.5" width="11" height="11" rx="2"/><path d="M15.5 8.5V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v7.5a2 2 0 0 0 2 2h2.5"/>',
  rectificar: '<path d="M4 12a8 8 0 1 0 2.3-5.6"/><path d="M4 4v4h4"/>',
  hecho: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  cerrar: '<path d="M6 6l12 12M18 6 6 18"/>',
  atras: '<path d="M15 5l-7 7 7 7"/>',
  adelante: '<path d="M9 5l7 7-7 7"/>',
  aviso: '<path d="M12 4 2.8 19.5h18.4z"/><path d="M12 10v4.5M12 17.2v.3"/>',
  salir: '<path d="M15 4h4v16h-4M10 16l-4-4 4-4M6 12h10"/>',
  luna: '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
  sol: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>',
  chispa: '<path d="M12 3.5 13.8 10l6.7 2-6.7 2L12 20.5 10.2 14l-6.7-2 6.7-2z"/>',
  cadena: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
  ojo: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
  compartir: '<circle cx="6" cy="12" r="2.4"/><circle cx="17.5" cy="6" r="2.4"/><circle cx="17.5" cy="18" r="2.4"/><path d="m8.2 11 7.2-3.8M8.2 13l7.2 3.8"/>',
  buscar: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/>',
  menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  girar: '<path d="M20 12a8 8 0 1 1-3-6.2"/><path d="M20 4v4h-4"/>',
  correo: '<rect x="3.5" y="5.5" width="17" height="13" rx="1.5"/><path d="m4 7 8 6 8-6"/>',
  repetir: '<path d="M4 11V9a3 3 0 0 1 3-3h12M16 3l3 3-3 3"/><path d="M20 13v2a3 3 0 0 1-3 3H5M8 21l-3-3 3-3"/>',
  cobro: '<circle cx="12" cy="12" r="8.5"/><path d="M15 8.6a4 4 0 1 0 0 6.8M7.5 11h6M7.5 13.2h6"/>',
  presupuesto: '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5"/><path d="M10 13h6M10 16.5h4"/>',
  pausa: '<path d="M9 6v12M15 6v12"/>',
  libro: '<path d="M4 5.5A1.5 1.5 0 0 1 5.5 4H11v16H5.5A1.5 1.5 0 0 1 4 18.5z"/><path d="M20 5.5A1.5 1.5 0 0 0 18.5 4H13v16h5.5a1.5 1.5 0 0 0 1.5-1.5z"/>',
};
export function icono(nombre, clase = "") {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", `icono ${clase}`.trim());
  svg.innerHTML = TRAZOS[nombre] || "";
  return svg;
}

// ── API ───────────────────────────────────────────────────────────────

export class ErrorApi extends Error {
  constructor(estado, mensaje, campo) { super(mensaje); this.estado = estado; this.campo = campo; }
}

function sesionPerdida(r, cuerpo, ruta) {
  if (r.status === 401 && !cuerpo.campo && ruta !== "/api/entrar")
    document.dispatchEvent(new CustomEvent("sfactura:sesion-perdida"));
}

export async function api(metodo, ruta, datos) {
  const opciones = { method: metodo, headers: { "X-Sfactura": "1" }, credentials: "same-origin" };
  if (datos !== undefined) {
    opciones.headers["Content-Type"] = "application/json";
    opciones.body = JSON.stringify(datos);
  }
  let r;
  try {
    r = await fetch(ruta, opciones);
  } catch {
    throw new ErrorApi(0, "No hay conexión con el servidor. Comprueba tu red y vuelve a intentarlo.");
  }
  const cuerpo = await r.json().catch(() => ({}));
  if (!r.ok) {
    sesionPerdida(r, cuerpo, ruta);
    throw new ErrorApi(r.status, cuerpo.error || "Algo ha fallado. Vuelve a intentarlo.", cuerpo.campo);
  }
  return cuerpo;
}

/** Sube un documento tal cual (el nombre va en la cabecera X-Nombre). */
export async function subir(ruta, archivo, nombre) {
  let r;
  try {
    r = await fetch(ruta, {
      method: "POST", credentials: "same-origin", body: archivo,
      headers: { "X-Sfactura": "1", "X-Nombre": encodeURIComponent(nombre || archivo.name || "documento"),
                 "Content-Type": "application/octet-stream" },
    });
  } catch {
    throw new ErrorApi(0, "No se ha podido subir: comprueba tu conexión.");
  }
  const cuerpo = await r.json().catch(() => ({}));
  if (!r.ok) {
    sesionPerdida(r, cuerpo, ruta);
    throw new ErrorApi(r.status, cuerpo.error || (r.status === 413 ? "El archivo pasa de 15 MB." : "No se ha podido subir."));
  }
  return cuerpo;
}

/** POST que responde línea a línea (NDJSON): llama a alEvento con cada objeto. */
export async function flujo(ruta, datos, alEvento) {
  let r;
  try {
    r = await fetch(ruta, {
      method: "POST", credentials: "same-origin",
      headers: { "X-Sfactura": "1", "Content-Type": "application/json" }, body: JSON.stringify(datos || {}),
    });
  } catch {
    throw new ErrorApi(0, "No hay conexión con el servidor.");
  }
  if (!r.ok) {
    const cuerpo = await r.json().catch(() => ({}));
    sesionPerdida(r, cuerpo, ruta);
    throw new ErrorApi(r.status, cuerpo.error || "Algo ha fallado. Vuelve a intentarlo.");
  }
  const lector = r.body.getReader();
  const deco = new TextDecoder();
  let resto = "";
  let final = null;
  const tratar = (linea) => {
    const ev = JSON.parse(linea);
    if (ev.tipo === "error") throw new ErrorApi(500, ev.error);
    if (ev.tipo === "fin") final = ev;
    else alEvento(ev);
  };
  for (;;) {
    const { value, done } = await lector.read();
    if (done) break;
    resto += deco.decode(value, { stream: true });
    let i;
    while ((i = resto.indexOf("\n")) >= 0) {
      const linea = resto.slice(0, i).trim();
      resto = resto.slice(i + 1);
      if (linea) tratar(linea);
    }
  }
  if (resto.trim()) tratar(resto.trim());
  if (!final) throw new ErrorApi(0, "Se ha cortado la conexión antes de acabar.");
  return final;
}

// ── formatos ──────────────────────────────────────────────────────────

const NUM = new Intl.NumberFormat("es-ES", { minimumFractionDigits: 2, maximumFractionDigits: 2, useGrouping: "always" });
export const euros = (v, simbolo = true) => {
  const n = Number(v);
  if (v === "" || v === null || v === undefined || Number.isNaN(n)) return "—";
  return NUM.format(n).replace("-", "−") + (simbolo ? " €" : "");
};
/** «1.234,5» o «1234.50» → número (NaN si no lo es). */
export function numero(texto) {
  if (typeof texto === "number") return texto;
  let t = String(texto ?? "").replace(/[€\s]/g, "").replace("%", "").replace("−", "-");
  if (!t) return NaN;
  if (t.includes(",") && t.includes(".")) t = t.lastIndexOf(",") > t.lastIndexOf(".") ? t.replace(/\./g, "").replace(",", ".") : t.replace(/,/g, "");
  else t = t.replace(",", ".");
  return Number(t);
}
/** número → texto para un campo editable («1234,5») */
export const paraCampo = (v) => (v === "" || v === null || v === undefined ? "" : String(v).replace(".", ","));
export const centimos = (n) => Math.round(Number(n) * 100) / 100;
export const pct = (v) => String(Number(v)).replace(".", ",");

/** Huella SHA-256 partida en dos mitades iguales, para que no quede un carácter suelto al cortar la línea. */
export const huellaPartida = (x) => [String(x).slice(0, 32), h("wbr"), String(x).slice(32)];
const MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
const MESES_CORTOS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sept", "oct", "nov", "dic"];
export const nombreMes = (m) => MESES[m - 1];
export function fechaCorta(iso) {
  if (!iso) return "Sin fecha";
  const [a, m, d] = iso.slice(0, 10).split("-").map(Number);
  return `${d} ${MESES_CORTOS[m - 1]}${a !== new Date().getFullYear() ? " " + a : ""}`;
}
export function fechaLarga(iso) {
  if (!iso) return "";
  const [a, m, d] = iso.slice(0, 10).split("-").map(Number);
  return `${d} de ${MESES[m - 1]} de ${a}`;
}
export const hoyIso = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};
export const trimestreDe = (iso) => Math.floor((Number(iso.slice(5, 7)) - 1) / 3) + 1;

export function tamano(bytes) {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1).replace(".", ",")} MB`;
}

export const CATEGORIAS = {
  suministros: "Luz, agua y gas", telefono: "Teléfono e internet", software: "Software y suscripciones",
  material: "Material de oficina", equipos: "Equipos e inversión", alquiler: "Alquiler",
  transporte: "Transporte y combustible", viajes: "Viajes y alojamiento", comidas: "Comidas y dietas",
  formacion: "Formación", profesionales: "Gestoría y profesionales", publicidad: "Publicidad",
  seguros: "Seguros", bancos: "Bancos y comisiones", otros: "Otros gastos",
};

/** Comprueba la letra o el dígito de control de un NIF, NIE o CIF (como hace el servidor). */
export function nifValido(texto) {
  const t = String(texto || "").toUpperCase().replace(/[\s.\-/]/g, "").replace(/^ES(?=.{9}$)/, "");
  const L = "TRWAGMYFPDXBNJZSQVHLCKE";
  if (/^\d{8}[A-Z]$/.test(t)) return L[Number(t.slice(0, 8)) % 23] === t[8];
  if (/^[XYZ]\d{7}[A-Z]$/.test(t)) return L[Number("XYZ".indexOf(t[0]) + t.slice(1, 8)) % 23] === t[8];
  if (/^[KLM]\d{7}[A-Z]$/.test(t)) return L[Number(t.slice(1, 8)) % 23] === t[8];
  if (/^[ABCDEFGHJNPQRSUVW]\d{7}[0-9A-J]$/.test(t)) {
    const d = t.slice(1, 8).split("").map(Number);
    const pares = d[1] + d[3] + d[5];
    const impares = [0, 2, 4, 6].reduce((s, i) => s + Math.floor(d[i] * 2 / 10) + (d[i] * 2) % 10, 0);
    const c = (10 - (pares + impares) % 10) % 10;
    if ("PQRSNW".includes(t[0])) return t[8] === "JABCDEFGHI"[c];
    if ("ABEH".includes(t[0])) return t[8] === String(c);
    return t[8] === String(c) || t[8] === "JABCDEFGHI"[c];
  }
  return false;
}

// ── avisos y diálogos ─────────────────────────────────────────────────

let avisoActual = null;
export function aviso(texto, { accion, tipo } = {}) {
  avisoActual?.remove();
  const el = h(`div.aviso-flotante${tipo ? "." + tipo : ""}`, { role: "status" }, h("span", null, texto),
    accion ? h("button", { type: "button", onclick: () => { el.remove(); accion.hacer(); } }, accion.texto) : null);
  document.body.append(el);
  avisoActual = el;
  setTimeout(() => el.remove(), accion ? 8000 : 4500);
}

export function confirmar({ titulo, texto, boton, peligro = true }) {
  const d = $("#modal-confirmar");
  $("#confirmar-titulo").textContent = titulo;
  $("#confirmar-texto").textContent = texto;
  const si = $("#confirmar-si");
  si.textContent = boton;
  si.classList.toggle("boton-peligro", peligro);
  si.classList.toggle("boton-principal", !peligro);
  d.returnValue = "";
  d.showModal();
  return new Promise((ok) => d.addEventListener("close", () => ok(d.returnValue === "si"), { once: true }));
}

export const sinMovimiento = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

export function errorEnFormulario(form, err) {
  const caja = form.querySelector(".aviso-form");
  form.querySelectorAll("[aria-invalid]").forEach((e) => e.removeAttribute("aria-invalid"));
  const campo = err.campo && form.elements[err.campo];
  if (campo && campo.focus) { campo.setAttribute("aria-invalid", "true"); campo.focus(); }
  if (caja) { caja.textContent = err.message; caja.hidden = false; }
  else aviso(err.message, { tipo: "error" });
}
export function limpiarFormulario(form) {
  const caja = form.querySelector(".aviso-form");
  if (caja) caja.hidden = true;
  form.querySelectorAll("[aria-invalid]").forEach((e) => e.removeAttribute("aria-invalid"));
}

/** Botón ocupado mientras dura una promesa. */
export async function ocupado(boton, trabajo) {
  if (!boton) return trabajo();
  boton.disabled = true;
  boton.setAttribute("aria-busy", "true");
  try { return await trabajo(); } finally { boton.disabled = false; boton.removeAttribute("aria-busy"); }
}

export function descargar(url) {
  const a = h("a", { href: url, download: "" });
  document.body.append(a);
  a.click();
  a.remove();
}

/** Un campo con su etiqueta: campo("Proveedor", h("input…")) */
export function campo(texto, control, ayuda) {
  return h("label.campo", null, h("span.campo-etq", null, texto), control, ayuda ? h("small", null, ayuda) : null);
}
