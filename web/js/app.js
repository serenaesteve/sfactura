// Arranque, acceso a la cuenta, enrutado (#/…) y el armazón de la app.
import { $, $$, api, aviso, errorEnFormulario, h, icono, limpiarFormulario, ocupado } from "./util.js";
import * as estado from "./estado.js";
import { vistaTrimestre } from "./trimestre.js";
import { vistaGastos, vistaGasto, subirArchivos } from "./gastos.js";
import { vistaFacturas, vistaFactura, vistaPresupuestos } from "./facturas.js";
import { vistaClientes } from "./clientes.js";
import { vistaAjustes, mostrarRescate } from "./ajustes.js";
import { abrirCamara } from "./camara.js";

const RUTAS = [
  [/^\/?$/, "trimestre", () => vistaTrimestre()],
  [/^\/trimestre\/(\d{4})\/([1-4])$/, "trimestre", (m) => vistaTrimestre(Number(m[1]), Number(m[2]))],
  [/^\/gastos$/, "gastos", () => vistaGastos()],
  [/^\/gastos\/(\d+)$/, "gastos", (m) => vistaGasto(Number(m[1]))],
  [/^\/facturas$/, "facturas", () => vistaFacturas()],
  [/^\/facturas\/nueva$/, "facturas", () => vistaFactura("nueva")],
  [/^\/facturas\/(\d+)$/, "facturas", (m) => vistaFactura(Number(m[1]))],
  [/^\/presupuestos$/, "presupuestos", () => vistaPresupuestos()],
  [/^\/presupuestos\/nuevo$/, "presupuestos", () => vistaFactura("nueva", "presupuesto")],
  [/^\/presupuestos\/(\d+)$/, "presupuestos", (m) => vistaFactura(Number(m[1]), "presupuesto")],
  [/^\/clientes$/, "clientes", () => vistaClientes()],
  [/^\/ajustes$/, "ajustes", () => vistaAjustes()],
];

let salirDeVista = null;

let turno = 0;   // cada navegación tiene su número: si llega tarde una vista ya superada, no se pinta

async function enrutar() {
  const mio = ++turno;
  const ruta = location.hash.replace(/^#/, "") || "/";
  if (ruta === "/camara") {
    history.replaceState(null, "", "#/gastos");
    abrirCamara();
    return enrutar();
  }
  for (const [patron, seccion, crear] of RUTAS) {
    const m = ruta.match(patron);
    if (!m) continue;
    $$("[data-seccion]").forEach((a) => (a.dataset.seccion === seccion ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
    if (salirDeVista) { try { salirDeVista(); } catch { /* nada */ } salirDeVista = null; }
    const vista = $("#vista");
    vista.replaceChildren(h("div.registro", null, h("div.esqueleto"), h("div.esqueleto"), h("div.esqueleto")));
    try {
      const resultado = await crear(m);
      if (mio !== turno) {
        try { resultado?.salir?.(); } catch { /* nada */ }
        return;
      }
      if (resultado?.nodo) {
        vista.replaceChildren(resultado.nodo);
        salirDeVista = resultado.salir || null;
        document.title = `${resultado.titulo || "sfactura"} · sfactura`;
      }
    } catch (err) {
      if (err.estado === 401 || mio !== turno) return;
      vista.replaceChildren(h("div.vacio", null, h("h2", null, err.estado === 404 ? "No está" : "No se ha podido abrir"),
        h("p", null, err.message), h("a.boton.boton-suave", { href: "#/" }, "Volver al trimestre")));
    }
    if (!sessionStorage.getItem("sfactura:sin-foco")) vista.focus({ preventScroll: true });
    sessionStorage.removeItem("sfactura:sin-foco");
    window.scrollTo(0, 0);
    return;
  }
  location.hash = "#/";
}

// ── acceso ───────────────────────────────────────────────────────────

function mostrarForm(id) {
  for (const f of ["form-entrar", "form-registro", "form-recuperar"]) $("#" + f).hidden = f !== id;
  const form = $("#" + id);
  limpiarFormulario(form);
  form.querySelector("input")?.focus();
}

function prepararAcceso() {
  $("#ir-registro").addEventListener("click", () => mostrarForm("form-registro"));
  $("#ir-recuperar").addEventListener("click", () => mostrarForm("form-recuperar"));
  $$("[data-ir-entrar]").forEach((b) => b.addEventListener("click", () => mostrarForm("form-entrar")));
  const enviar = (id, ruta, despues) => {
    const form = $("#" + id);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      limpiarFormulario(form);
      const datos = Object.fromEntries(new FormData(form));
      ocupado(form.querySelector("[type=submit]"), async () => {
        try {
          const r = await api("POST", ruta, datos);
          form.reset();
          await despues(r);
        } catch (err) {
          errorEnFormulario(form, err);
        }
      });
    });
  };
  enviar("form-entrar", "/api/entrar", () => entrarEnApp());
  enviar("form-registro", "/api/registro", async (r) => {
    await entrarEnApp("#/ajustes");
    mostrarRescate(r.rescate, true);
  });
  enviar("form-recuperar", "/api/recuperar", () => entrarEnApp());
}

// ── armazón ──────────────────────────────────────────────────────────

function prepararArmazon() {
  $$("[data-icono]").forEach((s) => s.replaceChildren(icono(s.dataset.icono)));
  const menu = $("#menu-cuenta");
  const boton = $("#boton-cuenta");
  const cerrarMenu = () => { menu.hidden = true; boton.setAttribute("aria-expanded", "false"); };
  boton.addEventListener("click", (e) => {
    e.stopPropagation();
    menu.hidden = !menu.hidden;
    boton.setAttribute("aria-expanded", String(!menu.hidden));
    if (!menu.hidden) menu.querySelector("a, button")?.focus();
  });
  document.addEventListener("click", (e) => { if (!menu.contains(e.target)) cerrarMenu(); });
  menu.addEventListener("keydown", (e) => { if (e.key === "Escape") { cerrarMenu(); boton.focus(); } });
  menu.addEventListener("click", (e) => { if (e.target.closest("a, button")) cerrarMenu(); });

  $("#boton-tema").addEventListener("click", () => {
    const oscuro = document.documentElement.dataset.tema !== "oscuro";
    document.documentElement.dataset.tema = oscuro ? "oscuro" : "claro";
    localStorage.setItem("sfactura:tema", oscuro ? "oscuro" : "claro");
    $("#boton-tema").textContent = oscuro ? "Tema claro" : "Tema oscuro";
  });
  $("#boton-tema").textContent = document.documentElement.dataset.tema === "oscuro" ? "Tema claro" : "Tema oscuro";
  $("#boton-salir").addEventListener("click", async () => {
    await api("POST", "/api/salir", {}).catch(() => {});
    location.hash = "";
    location.reload();
  });

  const entrada = $("#archivos");
  $("#boton-subir").addEventListener("click", () => entrada.click());
  entrada.addEventListener("change", () => {
    const lista = [...entrada.files];
    entrada.value = "";
    if (lista.length) subirArchivos(lista);
  });

  // arrastrar documentos a cualquier sitio de la app
  const soltar = $("#soltar");
  let capas = 0;
  const conArchivos = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
  window.addEventListener("dragenter", (e) => { if (!conArchivos(e)) return; capas++; soltar.hidden = false; });
  window.addEventListener("dragleave", (e) => { if (!conArchivos(e)) return; capas = Math.max(0, capas - 1); if (!capas) soltar.hidden = true; });
  window.addEventListener("dragover", (e) => { if (conArchivos(e)) e.preventDefault(); });
  window.addEventListener("drop", (e) => {
    if (!conArchivos(e)) return;
    e.preventDefault();
    capas = 0;
    soltar.hidden = true;
    const lista = [...e.dataTransfer.files].filter((f) => /pdf|image\//.test(f.type) || /\.(pdf|jpe?g|png|webp|heic|heif)$/i.test(f.name));
    if (lista.length) subirArchivos(lista);
    else aviso("Solo se leen PDF y fotos (JPG, PNG, WebP o HEIC del iPhone).", { tipo: "error" });
  });

  // atajos: N factura nueva, G subir gasto, / buscar
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest("input, textarea, select, [contenteditable], dialog")) return;
    if (e.key === "n") { e.preventDefault(); location.hash = "#/facturas/nueva"; }
    if (e.key === "g") { e.preventDefault(); entrada.click(); }
    if (e.key === "/") { const b = $("#vista input[type=search], #vista .frase input"); if (b) { e.preventDefault(); b.focus(); } }
  });

  document.addEventListener("sfactura:sesion-perdida", () => {
    aviso("Tu sesión ha caducado. Vuelve a entrar.", { tipo: "error" });
    setTimeout(() => location.reload(), 1500);
  });
  document.addEventListener("sfactura:pendientes", (e) => {
    const n = e.detail;
    const el = $("#pendientes");
    el.hidden = !n;
    el.textContent = n;
    el.title = `${n} gastos por revisar`;
  });
  window.addEventListener("hashchange", enrutar);
}

async function entrarEnApp(destino) {
  const yo = await api("GET", "/api/yo");
  if (!yo.usuario) throw new Error("sin sesión");
  estado.ponerUsuario(yo.usuario, yo.completo);
  $("#acceso").hidden = true;
  $("#app").hidden = false;
  const nombre = yo.usuario.nombre || "";
  $("#boton-cuenta").textContent = nombre.split(/\s+/).slice(0, 2).map((p) => p[0]).join("").toUpperCase() || "·";
  $("#menu-quien").textContent = `${nombre} · ${yo.usuario.correo}`;
  if (destino) {
    if (location.hash === destino) await enrutar();
    else location.hash = destino;
  } else await enrutar();
  estado.contarPendientes();
}

async function arrancar() {
  const tema = localStorage.getItem("sfactura:tema") || (matchMedia("(prefers-color-scheme: dark)").matches ? "oscuro" : "claro");
  document.documentElement.dataset.tema = tema;
  prepararAcceso();
  prepararArmazon();
  try {
    const yo = await api("GET", "/api/yo");
    $("#arranque").hidden = true;
    if (yo.usuario) await entrarEnApp();
    else {
      $("#acceso").hidden = false;
      if (!yo.registro) $("#cambio-registro").hidden = true;
      mostrarForm(new URLSearchParams(location.search).has("registro") ? "form-registro" : "form-entrar");
    }
  } catch (err) {
    $("#arranque").replaceChildren(h("p", null, err.message || "No se ha podido abrir sfactura."));
  }
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
}

arrancar();
