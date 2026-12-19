// Lo que sale: facturas y presupuestos (el mismo editor con el papel en directo), la frase, los cobros,
// las facturas que se repiten y el envío por correo.
import {
  $, api, aviso, campo, confirmar, descargar, euros, fechaCorta, fechaLarga, flujo, h, hoyIso, huellaPartida, icono, nifValido,
  nombreMes, numero, ocupado, paraCampo, pct,
} from "./util.js";
import * as estado from "./estado.js";

const TIPOS = { F1: "Factura", F2: "Simplificada", R1: "Rectificativa", R4: "Rectificativa" };
const EXENCION = "Operación exenta de IVA (art. 20 de la Ley 37/1992)";
// lo que cambia entre una factura y un presupuesto
const DOC = {
  factura: { api: "/api/facturas", ruta: "#/facturas", nombre: "factura", Nombre: "Factura", lista: "Facturas", preparar: "Preparar factura",
    total: "Total a cobrar", vence: "Vencimiento" },
  presupuesto: { api: "/api/presupuestos", ruta: "#/presupuestos", nombre: "presupuesto", Nombre: "Presupuesto", lista: "Presupuestos",
    preparar: "Preparar presupuesto", total: "Total del presupuesto", vence: "Válido hasta" },
};
const COBRO = { cobrada: "Cobrada", pendiente: "Por cobrar", vencida: "Vencida" };
const ESTADO_PRESUPUESTO = { abierto: "Abierto", aceptado: "Aceptado", rechazado: "Rechazado" };
const EJEMPLOS = [
  "3 horas de diseño web a Ana López a 40 €/h, con IRPF",
  "Logotipo 450 y tarjetas de visita 2 ud a 35 para Estudio Norte, a 30 días",
  "Clase de yoga para Marta Ruiz, 60 euros IVA incluido",
];

// ── la frase ─────────────────────────────────────────────────────────

function barraFrase({ grande = true, modo = "factura" } = {}) {
  const doc = DOC[modo];
  const entrada = h("input", { type: "text", name: "frase", autocomplete: "off", maxlength: 600, "aria-label": `Describe ${modo === "factura" ? "la factura" : "el presupuesto"} en una frase`,
    placeholder: EJEMPLOS[Math.floor(Math.random() * EJEMPLOS.length)] });
  const boton = h("button.boton.boton-principal", { type: "submit" }, doc.preparar);
  const ayuda = h("p.frase-ayuda", { role: "status" }, modo === "factura" ? "Escribe a quién, qué y cuánto. La IA prepara el borrador y tú lo revisas antes de emitirlo. "
    : "Escribe para quién, qué y cuánto. La IA prepara el presupuesto y tú lo repasas antes de enviarlo. ",
    h("button.enlace", { type: "button", onclick: () => { entrada.value = entrada.placeholder; entrada.focus(); } }, "Probar con el ejemplo"));
  const form = h("form.frase", { onsubmit: (e) => {
    e.preventDefault();
    const texto = entrada.value.trim();
    if (!texto) { entrada.focus(); return; }
    ocupado(boton, async () => {
      entrada.disabled = true;
      boton.textContent = "Preparando…";
      ayuda.textContent = "La IA está leyendo la frase…";
      try {
        const fin = await flujo("/api/frase", { texto, destino: modo }, (ev) => {
          if (ev.tipo === "cola") ayuda.textContent = ev.puesto ? `Esperando turno de la IA (hay ${ev.puesto} delante)…` : "Empezando…";
          if (ev.tipo === "escribiendo") ayuda.textContent = "Escribiendo el borrador…";
        });
        const hecho = fin[modo];
        if (fin.cliente_nuevo) aviso(`«${hecho.cliente.nombre}» no está en tus clientes${modo === "factura" ? ": añade su NIF para que sea una factura completa" : ""}.`);
        location.hash = `${doc.ruta}/${hecho.id}`;
      } catch (err) {
        ayuda.textContent = err.message;
        entrada.disabled = false;
        boton.textContent = doc.preparar;
        entrada.focus();
      }
    });
  } }, icono("chispa"), entrada, boton);
  return grande ? [form, ayuda] : [form];
}

// ── el registro ──────────────────────────────────────────────────────

function chipFactura(f) {
  if (f.estado === "borrador") return h("span.estado.borrador", null, "Borrador");
  if (f.cobro) return h(`span.estado.cobro-${f.cobro}`, null, COBRO[f.cobro]);
  return h("span.estado.emitida", null, f.tipo === "R1" || f.tipo === "R4" ? "Rectificativa" : "Rectificada");
}

export async function vistaFacturas() {
  const { facturas, por_cobrar: porCobrar, preparadas, recurrentes } = await api("GET", "/api/facturas");
  if (preparadas) aviso(preparadas === 1 ? "He preparado el borrador de una factura que se repite: revísalo y emítelo."
    : `He preparado ${preparadas} borradores de facturas que se repiten: revísalos y emítelos.`);
  let filtro = "todas";
  let busca = "";
  const lista = h("div");

  const pastillas = h("div.pastillas", { role: "group", "aria-label": "Filtrar" });
  const elegir = (k) => {
    filtro = k;
    pastillas.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.f === k)));
    pintar();
  };
  for (const [k, t] of [["todas", "Todas"], ["borrador", "Borradores"], ["cobrar", "Por cobrar"], ["emitida", "Emitidas"]]) {
    pastillas.append(h("button", { type: "button", "aria-pressed": String(filtro === k), dataset: { f: k }, onclick: () => elegir(k) }, t));
  }
  const buscador = h("label.buscador", null, icono("buscar"), h("span.oculto", null, "Buscar facturas"),
    h("input.entrada", { type: "search", placeholder: "Buscar cliente, número o concepto", oninput: (e) => { busca = e.target.value.toLowerCase(); pintar(); } }));

  const pasa = (f) => filtro === "todas" || (filtro === "cobrar" ? ["pendiente", "vencida"].includes(f.cobro) : f.estado === filtro);
  function pintar() {
    const visibles = facturas.filter((f) => pasa(f) &&
      (!busca || `${f.codigo || ""} ${f.cliente?.nombre || ""} ${f.cliente?.nif || ""} ${f.concepto}`.toLowerCase().includes(busca)));
    if (!facturas.length) {
      lista.replaceChildren(h("div.registro", null, h("div.vacio", null, h("h2", null, "Aún no has emitido ninguna factura"),
        h("p", null, "Escríbela arriba en una frase o empieza una en blanco. La primera llevará el número 1 de este año."),
        h("a.boton.boton-suave", { href: "#/facturas/nueva" }, icono("mas"), "Factura en blanco"))));
      return;
    }
    if (!visibles.length) {
      lista.replaceChildren(h("div.registro", null, h("div.vacio", null, h("p", null, filtro === "cobrar" && !busca ? "No te deben nada: todas tus facturas están cobradas." : "Nada coincide con lo que buscas."))));
      return;
    }
    const reg = h("div.registro");
    let mes = null;
    for (const f of visibles) {
      const clave = f.fecha.slice(0, 7);
      if (clave !== mes) {
        mes = clave;
        const suma = visibles.filter((x) => x.fecha.startsWith(clave) && x.estado === "emitida").reduce((s, x) => s + Number(x.base), 0);
        reg.append(h("div.registro-mes", null, h("span", null, `${nombreMes(Number(clave.slice(5)))} ${clave.slice(0, 4)}`),
          h("span.importe", null, suma ? `${euros(suma)} sin IVA` : "")));
      }
      const vence = f.cobro === "vencida" ? ` · venció el ${fechaCorta(f.vencimiento)}` : f.cobro === "pendiente" && f.vencimiento ? ` · vence el ${fechaCorta(f.vencimiento)}` : "";
      reg.append(h("a.asiento.sale", { href: `#/facturas/${f.id}` },
        h("span.fecha", null, fechaCorta(f.fecha)),
        h("span.quien", null, h("b", null, f.cliente?.nombre || "Sin cliente"), h("small", null, (f.concepto || "Sin conceptos") + vence)),
        h("span.cat.mono", null, f.codigo || "—"),
        h("span.importe", null, euros(f.total)),
        chipFactura(f)));
    }
    lista.replaceChildren(reg);
  }
  pintar();

  const bandas = [];
  if (porCobrar.n) {
    bandas.push(h(`div.banda.cobros${porCobrar.vencidas ? ".revisar" : ""}`, null, icono(porCobrar.vencidas ? "aviso" : "cobro"),
      h("span", null, `Te deben ${euros(porCobrar.total)} de ${porCobrar.n === 1 ? "1 factura" : `${porCobrar.n} facturas`}`,
        porCobrar.vencidas ? h("b", null, ` · ${porCobrar.vencidas === 1 ? "1 vencida" : `${porCobrar.vencidas} vencidas`} (${euros(porCobrar.total_vencido)})`) : "."),
      h("button.boton.boton-suave.boton-peq", { type: "button", onclick: () => elegir("cobrar") }, "Ver cuáles")));
  }

  const cabeza = h("div.vista-cabeza", null,
    h("div", null, h("h1", null, "Facturas"), h("p.sub", null, "Lo que sale. Numeración correlativa por año y registro VeriFactu en cada una.")),
    h("div.acciones", null, h("a.boton.boton-fantasma", { href: "#/presupuestos" }, icono("presupuesto"), "Presupuestos"),
      h("a.boton.boton-suave", { href: "#/facturas/nueva" }, icono("mas"), "En blanco")));
  return { nodo: h("div", null, cabeza, ...barraFrase(), ...bandas, h("div.herramientas", null, pastillas, buscador), lista, seRepiten(recurrentes)), titulo: "Facturas" };
}

function seRepiten(recurrentes) {
  if (!recurrentes.length) return null;
  const caja = h("section.bloque.repiten", { "aria-labelledby": "repiten-titulo" });
  const pintar = () => {
    caja.replaceChildren(h("h2#repiten-titulo", null, "Se repiten", h("small", null, "se prepara un borrador en su fecha")));
    if (!recurrentes.length) { caja.remove(); return; }
    for (const r of recurrentes) {
      const pausar = h("button.boton.boton-fantasma.boton-peq", { type: "button", onclick: (e) => ocupado(e.currentTarget, async () => {
        Object.assign(r, await api("PUT", `/api/recurrentes/${r.id}`, { activa: !r.activa }));
        aviso(r.activa ? `Reanudada: la próxima es del ${fechaLarga(r.proxima)}.` : "En pausa: no se preparará ninguna hasta que la reanudes.");
        pintar();
      }) }, icono(r.activa ? "pausa" : "repetir", "peq"), r.activa ? "Pausar" : "Reanudar");
      const quitar = h("button.boton.boton-fantasma.boton-peq", { type: "button", "aria-label": `Dejar de repetir la factura de ${r.cliente || "sin cliente"}`, onclick: async () => {
        if (!await confirmar({ titulo: "¿Dejar de repetirla?", texto: "Las facturas que ya se prepararon se quedan como están.", boton: "Dejar de repetir" })) return;
        await api("DELETE", `/api/recurrentes/${r.id}`);
        recurrentes.splice(recurrentes.indexOf(r), 1);
        pintar();
      } }, icono("cerrar", "peq"));
      caja.append(h(`div.repite${r.activa ? "" : ".en-pausa"}`, null,
        h("span.quien", null, h("b", null, r.cliente || "Sin cliente"), h("small", null, r.concepto || "Sin conceptos")),
        h("span.cada", null, r.cada_texto, h("small", null, r.activa ? `próxima: ${fechaCorta(r.proxima)}` : "en pausa")),
        h("span.importe", null, euros(r.total)), h("span.botones", null, pausar, quitar)));
    }
  };
  pintar();
  return caja;
}

export async function vistaPresupuestos() {
  const { presupuestos } = await api("GET", "/api/presupuestos");
  let filtro = "todos";
  const lista = h("div");
  const pastillas = h("div.pastillas", { role: "group", "aria-label": "Filtrar" });
  for (const [k, t] of [["todos", "Todos"], ["abierto", "Abiertos"], ["aceptado", "Aceptados"], ["rechazado", "Rechazados"]]) {
    pastillas.append(h("button", { type: "button", "aria-pressed": String(filtro === k), dataset: { f: k }, onclick: () => {
      filtro = k;
      pastillas.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.f === k)));
      pintar();
    } }, t));
  }
  function pintar() {
    if (!presupuestos.length) {
      lista.replaceChildren(h("div.registro", null, h("div.vacio", null, h("h2", null, "Aún no has hecho ningún presupuesto"),
        h("p", null, "Escríbelo arriba en una frase o empieza uno en blanco. Cuando el cliente diga que sí, lo conviertes en factura con un clic."),
        h("a.boton.boton-suave", { href: "#/presupuestos/nuevo" }, icono("mas"), "Presupuesto en blanco"))));
      return;
    }
    const visibles = presupuestos.filter((p) => filtro === "todos" || p.estado === filtro);
    if (!visibles.length) { lista.replaceChildren(h("div.registro", null, h("div.vacio", null, h("p", null, "No hay ninguno así.")))); return; }
    lista.replaceChildren(h("div.registro", null, visibles.map((p) => h("a.asiento.sale", { href: `#/presupuestos/${p.id}` },
      h("span.fecha", null, fechaCorta(p.fecha)),
      h("span.quien", null, h("b", null, p.cliente?.nombre || "Sin cliente"),
        h("small", null, (p.concepto || "Sin conceptos") + (p.enviado ? ` · enviado el ${fechaCorta(p.enviado.en)}` : ""))),
      h("span.cat.mono", null, p.codigo),
      h("span.importe", null, euros(p.total)),
      h(`span.estado.presupuesto-${p.caducado ? "caducado" : p.estado}`, null, p.caducado ? "Caducado" : ESTADO_PRESUPUESTO[p.estado])))));
  }
  pintar();
  const cabeza = h("div.vista-cabeza", null,
    h("div", null, h("a.volver", { href: "#/facturas" }, icono("atras"), "Facturas"), h("h1", null, "Presupuestos"),
      h("p.sub", null, "Lo que ofreces. Cuando te dicen que sí, se convierte en factura con un clic.")),
    h("div.acciones", null, h("a.boton.boton-suave", { href: "#/presupuestos/nuevo" }, icono("mas"), "En blanco")));
  return { nodo: h("div", null, cabeza, ...barraFrase({ modo: "presupuesto" }), h("div.herramientas", null, pastillas), lista), titulo: "Presupuestos" };
}

// ── cálculo (igual que el servidor; el servidor manda) ───────────────

const redondear = (x) => Math.sign(x) * Math.round((Math.abs(x) + 1e-9) * 100) / 100;
export function calcular(lineas, irpf) {
  const bases = new Map();
  const conImporte = lineas.map((ln) => {
    const importe = redondear((numero(ln.cantidad) || 0) * (numero(ln.precio) || 0) * (100 - (numero(ln.descuento) || 0)) / 100);
    const tipo = Number(ln.iva);
    bases.set(tipo, redondear((bases.get(tipo) || 0) + importe));
    return { ...ln, importe };
  });
  const desglose = [...bases.entries()].sort((a, b) => b[0] - a[0]).map(([tipo, base]) => ({ tipo, base, cuota: redondear(base * tipo / 100) }));
  const base = redondear(desglose.reduce((s, d) => s + d.base, 0));
  const cuota = redondear(desglose.reduce((s, d) => s + d.cuota, 0));
  const retencion = redondear(base * (numero(irpf) || 0) / 100);
  return { lineas: conImporte, desglose, base, cuota, irpf: retencion, irpf_tipo: numero(irpf) || 0, importe: redondear(base + cuota), total: redondear(base + cuota - retencion) };
}

// ── el papel ─────────────────────────────────────────────────────────

function direccion(d) {
  const l = [];
  if (d.direccion) l.push(d.direccion);
  const lugar = [d.cp, d.ciudad].filter(Boolean).join(" ");
  if (lugar || d.provincia) l.push(lugar + (d.provincia && d.provincia !== d.ciudad ? ` (${d.provincia})` : ""));
  return l;
}

function hoja(f, emisor) {
  const t = f.totales;
  const presupuesto = f.documento === "presupuesto";
  const emitida = f.estado === "emitida";
  const tipo = presupuesto ? "PRESUPUESTO" : { F2: "FACTURA SIMPLIFICADA", R1: "FACTURA RECTIFICATIVA", R4: "FACTURA RECTIFICATIVA" }[f.tipo] || "FACTURA";
  const c = f.cliente || {};
  const filas = (t.lineas.length ? t.lineas : [{ concepto: "", cantidad: "", precio: "", iva: "", importe: "" }]).map((ln) =>
    h("tr", null, h("td", null, ln.concepto || h("span.hf-gris", null, "Concepto")), h("td", null, ln.cantidad === "" ? "" : pct(ln.cantidad)),
      h("td", null, ln.precio === "" ? "" : euros(numero(ln.precio), false)), h("td", null, ln.iva === "" ? "" : `${pct(ln.iva)} %`),
      h("td", null, ln.importe === "" ? "" : euros(ln.importe, false))));
  const totales = h("div.hf-totales", null, h("div", null, h("span", null, "Base imponible"), h("span", null, euros(t.base))));
  for (const d of t.desglose) {
    totales.append(h("div", null, h("span", null, Number(d.tipo) === 0 ? "Exento" : `IVA ${pct(d.tipo)} %${t.desglose.length > 1 ? ` de ${euros(d.base)}` : ""}`), h("span", null, euros(d.cuota))));
  }
  if (Number(t.irpf)) totales.append(h("div", null, h("span", null, `Retención IRPF ${pct(t.irpf_tipo)} %`), h("span", null, euros(-Number(t.irpf)))));
  totales.append(h("div.total", null, h("span", null, "TOTAL"), h("span", null, euros(t.total))));
  const notas = [];
  if (t.desglose.some((d) => Number(d.tipo) === 0) && f.exencion) notas.push(["Exención de IVA", f.exencion]);
  const pago = [f.forma_pago, !presupuesto && emisor.iban && /^transf/i.test(f.forma_pago || "") ? `IBAN ${emisor.iban}` : ""].filter(Boolean).join(" · ");
  if (pago) notas.push(["Forma de pago", pago]);
  if (f.notas) notas.push(["Notas", f.notas]);

  const numeroDoc = presupuesto ? (f.codigo ? h("b", null, f.codigo) : h("b.pendiente", null, "N.º al guardar"))
    : emitida ? h("b", null, f.codigo) : h("b.pendiente", null, "N.º al emitir");
  // el sello va en el hueco a la izquierda de los totales: así nunca tapa una línea ni un importe
  const sello = presupuesto ? (f.estado === "aceptado" ? h("div.hf-sello", { "aria-hidden": "true" }, "ACEPTADO") : null)
    : emitida ? h("div.hf-sello", { "aria-hidden": "true" }, "EMITIDA") : null;
  const marca = !presupuesto && !emitida ? h("div.hf-borrador", { "aria-hidden": "true" }, h("span", null, "BORRADOR")) : null;
  return h("article.hoja-factura", { style: { "--color-factura": emisor.color || "#1d6f6a" }, "aria-label": `Vista previa ${presupuesto ? "del presupuesto" : "de la factura"}` },
    h("div.hf-cabeza", null,
      h("div.hf-emisor", null, h("b", null, emisor.nombre || "Tu nombre fiscal"), h("div.hf-gris", null, `NIF ${emisor.nif || "—"}`),
        ...direccion(emisor).map((l) => h("div.hf-gris", null, l))),
      h("div.hf-numero", null, h("div.tipo", null, tipo), numeroDoc,
        h("div.hf-gris", null, `Fecha: ${fechaLarga(f.fecha)}`), f.vencimiento ? h("div.hf-gris", null, `${presupuesto ? "Válido hasta" : "Vence"}: ${fechaLarga(f.vencimiento)}`) : null)),
    h("div.hf-cliente", null, h("div.etq", null, presupuesto ? "PARA" : "FACTURAR A"),
      c.nombre ? h("b", null, c.nombre) : h("b.falta", null, "Elige o escribe el cliente"),
      c.nif ? h("div.hf-gris", null, `NIF ${c.nif}`) : null, ...direccion(c).map((l) => h("div.hf-gris", null, l)),
      f.rectifica ? h("div.hf-gris", { style: { "margin-top": ".6em" } }, `Rectifica la factura ${f.rectifica.codigo} del ${f.rectifica.fecha}. ${f.rectifica.motivo || ""}`) : null),
    h("table.hf-tabla", null, h("thead", null, h("tr", null, ...["CONCEPTO", "CANT.", "PRECIO", "IVA", "IMPORTE"].map((x) => h("th", null, x)))), h("tbody", null, filas)),
    h("div.hf-zona-totales", null, sello, totales),
    notas.length ? h("div.hf-notas", null, ...notas.map(([e, txt]) => h("div", { style: { "margin-bottom": ".7em" } }, h("div.etq", null, e.toUpperCase()), h("div", null, txt)))) : null,
    emitida && !presupuesto && f.registro ? h("div.hf-pie", null, h("img", { src: `/api/facturas/${f.id}/qr.svg`, alt: "Código QR tributario de VeriFactu" }),
      h("div", null, h("div.leyenda", null, "Registro VeriFactu de prueba · no remitido a la AEAT"), h("div.huella", null, "Huella ", huellaPartida(f.registro.huella)))) : null,
    marca);
}

// ── el editor ────────────────────────────────────────────────────────

const VACIA = (modo) => ({
  id: null, estado: modo === "factura" ? "borrador" : "abierto", tipo: "F1", fecha: hoyIso(), cliente: {}, cliente_id: null, lineas: [],
  irpf: estado.usuario.perfil.irpf ?? "15", notas: "", forma_pago: estado.usuario.perfil.forma_pago || "Transferencia bancaria",
  exencion: "", documento: modo === "factura" ? undefined : "presupuesto",
  vencimiento: modo === "presupuesto" ? sumarDias(hoyIso(), 30) : estado.usuario.perfil.vence_dias ? sumarDias(hoyIso(), estado.usuario.perfil.vence_dias) : "",
});
function sumarDias(iso, dias) {
  const d = new Date(`${iso}T12:00:00`);
  d.setDate(d.getDate() + Number(dias));
  return d.toISOString().slice(0, 10);
}

export async function vistaFactura(id, modo = "factura") {
  const doc = DOC[modo];
  const esPresupuesto = modo === "presupuesto";
  let f = id === "nueva" ? VACIA(modo) : await api("GET", `${doc.api}/${id}`);
  if (f.estado === "emitida") return vistaEmitida(f);
  if (esPresupuesto && f.estado === "aceptado") return vistaAceptado(f);
  const perfil = estado.usuario.perfil;
  const { clientes } = await api("GET", "/api/clientes");
  if (!f.lineas.length) f.lineas = [{ concepto: "", cantidad: "1", precio: "", iva: perfil.iva || "21" }];
  let guardando = null;
  let pendiente = false;
  let creando = null;

  const papel = h("div");
  const totalGrande = h("b", null, "0,00 €");
  const faltan = h("ul.faltan", { hidden: true });
  const guardado = h("small", { role: "status", style: { color: "var(--tinta-3)" } });

  // — cliente —
  const CL = [["nombre", "Nombre o razón social", "organization"], ["nif", "NIF / CIF"], ["direccion", "Dirección", "street-address"],
    ["cp", "Código postal", "postal-code"], ["ciudad", "Ciudad", "address-level2"], ["correo", "Correo", "email"]];
  const cc = Object.fromEntries(CL.map(([k, , auto]) => [k, h(`input.entrada${k === "nif" ? ".mono" : ""}`, { name: `cliente_${k}`, autocomplete: auto ? `section-cliente ${auto}` : "off", value: f.cliente?.[k] || "" })]));
  const sugerencias = h("div.sugerencias", { role: "listbox", hidden: true });
  const elegido = h("p", { style: { "font-size": "var(--t-xs)", color: "var(--tinta-3)" } });
  const pintarElegido = () => {
    elegido.textContent = f.cliente_id ? `De tu agenda de clientes. Los cambios solo valen para ${esPresupuesto ? "este presupuesto" : "esta factura"}.`
      : (cc.nombre.value ? `Cliente nuevo: se guardará en tu agenda al ${esPresupuesto ? "emitir su factura" : "emitir"}.` : "");
  };
  function sugerir() {
    const q = cc.nombre.value.trim().toLowerCase();
    const opciones = clientes.filter((c) => !q || `${c.nombre} ${c.nif}`.toLowerCase().includes(q)).slice(0, 8);
    if (!opciones.length || (opciones.length === 1 && opciones[0].nombre.toLowerCase() === q)) { sugerencias.hidden = true; return; }
    sugerencias.replaceChildren(...opciones.map((c, i) => h("button", { type: "button", role: "option", "aria-selected": String(i === 0),
      onmousedown: (e) => e.preventDefault(), onclick: () => elegirCliente(c) }, c.nombre, c.nif ? h("small", null, c.nif) : null)));
    sugerencias.hidden = false;
  }
  function elegirCliente(c) {
    for (const [k] of CL) cc[k].value = c[k] || "";
    f.cliente_id = c.id;
    sugerencias.hidden = true;
    pintarElegido();
    cambio();
  }
  cc.nombre.addEventListener("input", () => { f.cliente_id = null; sugerir(); pintarElegido(); });
  cc.nombre.addEventListener("focus", sugerir);
  cc.nombre.addEventListener("blur", () => setTimeout(() => { sugerencias.hidden = true; }, 120));
  cc.nombre.addEventListener("keydown", (e) => {
    const ops = [...sugerencias.querySelectorAll("button")];
    if (sugerencias.hidden || !ops.length) return;
    const i = ops.findIndex((b) => b.getAttribute("aria-selected") === "true");
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const n = (i + (e.key === "ArrowDown" ? 1 : -1) + ops.length) % ops.length;
      ops.forEach((b, j) => b.setAttribute("aria-selected", String(j === n)));
    } else if (e.key === "Enter") { e.preventDefault(); ops[Math.max(0, i)].click(); }
    else if (e.key === "Escape") sugerencias.hidden = true;
  });
  cc.nif.addEventListener("change", () => {
    const v = cc.nif.value.trim();
    cc.nif.toggleAttribute("aria-invalid", Boolean(v) && !nifValido(v) && !/^[A-Z]{2}[A-Z0-9]{4,14}$/i.test(v));
  });

  // — fechas e impuestos —
  const fecha = h("input.entrada", { type: "date", name: "fecha", value: f.fecha, max: hoyIso() });
  const vence = h("input.entrada", { type: "date", name: "vencimiento", value: f.vencimiento || "" });
  const irpf = h("select.entrada", { name: "irpf" }, ["0", "7", "15", "19"].map((v) => h("option", { value: v }, v === "0" ? "Sin retención" : `${v} %`)));
  if (![...irpf.options].some((o) => o.value === String(Number(f.irpf)))) irpf.append(h("option", { value: String(Number(f.irpf)) }, `${pct(f.irpf)} %`));
  irpf.value = String(Number(f.irpf));
  const formaPago = h("input.entrada", { name: "forma_pago", value: f.forma_pago || "", maxlength: 120, list: "formas-pago" });
  const formas = h("datalist#formas-pago", null, ["Transferencia bancaria", "Bizum", "Tarjeta", "Efectivo", "Domiciliación bancaria"].map((x) => h("option", { value: x })));
  const notas = h("textarea.entrada", { name: "notas", maxlength: 1000, rows: 2 }, f.notas || "");
  const exencion = h("input.entrada", { name: "exencion", value: f.exencion || "", maxlength: 200, placeholder: EXENCION });
  const campoExencion = campo("Motivo de la exención de IVA", exencion, "Obligatorio en las líneas al 0 %.");
  const motivo = f.rectifica ? h("input.entrada", { name: "motivo", value: f.rectifica.motivo || "", maxlength: 300 }) : null;

  // — líneas —
  const cuerpo = h("div.lineas");
  function anadirLinea(ln = { concepto: "", cantidad: "1", precio: "", iva: perfil.iva || "21" }, enfocar = false) {
    const concepto = h("textarea.entrada", { rows: 1, "aria-label": "Concepto", placeholder: "Qué has hecho o vendido", maxlength: 500 }, ln.concepto || "");
    const cantidad = h("input.entrada.num", { inputmode: "decimal", "aria-label": "Cantidad", value: paraCampo(ln.cantidad) });
    const precio = h("input.entrada.num", { inputmode: "decimal", "aria-label": "Precio por unidad, sin IVA", placeholder: "0,00", value: paraCampo(ln.precio) });
    const iva = h("select.entrada", { "aria-label": "IVA" }, ["21", "10", "4", "0"].map((v) => h("option", { value: v }, `${v} %`)));
    iva.value = String(Number(ln.iva));
    const fila = h("div.linea", { dataset: { descuento: ln.descuento || "0" } }, concepto, cantidad, precio, iva,
      h("button.boton.boton-fantasma.boton-icono", { type: "button", "aria-label": "Quitar esta línea", onclick: () => {
        fila.remove();
        if (!cuerpo.children.length) anadirLinea();
        cambio();
      } }, icono("cerrar", "peq")));
    const crecer = () => { concepto.style.height = "auto"; concepto.style.height = `${Math.max(38, concepto.scrollHeight + 2)}px`; };
    concepto.addEventListener("input", crecer);
    precio.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); anadirLinea(undefined, true); } });
    cuerpo.append(fila);
    requestAnimationFrame(crecer);
    if (enfocar) concepto.focus();
  }
  f.lineas.forEach((ln) => anadirLinea(ln));

  function leer() {
    const cliente = Object.fromEntries(CL.map(([k]) => [k, cc[k].value.trim()]));
    const lineas = [...cuerpo.children].map((fila) => {
      const [concepto, cantidad, precio, iva] = fila.querySelectorAll("textarea, input, select");
      return { concepto: concepto.value.trim(), cantidad: cantidad.value.trim() === "" ? "1" : String(numero(cantidad.value)),
        precio: precio.value.trim() === "" ? "0" : String(numero(precio.value)), iva: iva.value, descuento: fila.dataset.descuento };
    }).filter((ln) => ln.concepto || Number(ln.precio));
    return { cliente, cliente_id: f.cliente_id, lineas, irpf: irpf.value, fecha: fecha.value, vencimiento: vence.value,
      forma_pago: formaPago.value.trim(), notas: notas.value.trim(), exencion: exencion.value.trim(), ...(motivo ? { motivo: motivo.value.trim() } : {}) };
  }

  function comprobar(d, t) {
    const m = [];
    if (!estado.completo.ok) m.push(h("li", null, "Completa tus datos fiscales en ", h("a", { href: "#/ajustes" }, "Ajustes"), "."));
    if (!d.lineas.length) m.push(h("li", null, "Añade al menos una línea con su precio."));
    if (d.lineas.some((ln) => !ln.concepto)) m.push(h("li", null, "Cada línea necesita su concepto."));
    if (esPresupuesto) {
      if (!d.cliente.nombre) m.push(h("li", null, "Pon para quién es el presupuesto."));
      return m;
    }
    const rect = f.tipo === "R1" || f.tipo === "R4";
    if (!rect && t.total <= 0 && d.lineas.length) m.push(h("li", null, "El total tiene que ser mayor que cero."));
    if (!(d.cliente.nombre && d.cliente.nif) && (rect || Math.abs(t.importe) > 400)) m.push(h("li", null, "Pon el nombre y el NIF del cliente: sin ellos solo se puede hacer una factura simplificada de hasta 400 €."));
    if (d.cliente.nif && !nifValido(d.cliente.nif) && !/^[A-Z]{2}[A-Z0-9]{4,14}$/i.test(d.cliente.nif)) m.push(h("li", null, "El NIF del cliente no es válido."));
    if (t.desglose.some((x) => x.tipo === 0) && !d.exencion) m.push(h("li", null, "Explica por qué hay líneas sin IVA."));
    if (rect && !(motivo?.value.trim())) m.push(h("li", null, "Explica el motivo de la rectificación."));
    if (d.fecha > hoyIso()) m.push(h("li", null, "La fecha no puede ser posterior a hoy."));
    return m;
  }

  const emitir = h("button.boton.boton-principal", { type: "button" }, icono("hecho"), esPresupuesto ? "Convertir en factura" : "Emitir factura");
  function pintar() {
    const d = leer();
    const t = calcular(d.lineas, d.irpf);
    totalGrande.textContent = euros(t.total);
    campoExencion.hidden = !t.desglose.some((x) => x.tipo === 0);
    const vista = { ...f, ...d, totales: t, tipo: !esPresupuesto && f.tipo === "F1" && !(d.cliente.nombre && d.cliente.nif) && t.importe <= 400 && t.importe > 0 ? "F2" : f.tipo };
    papel.replaceChildren(hoja(vista, perfil));
    const m = comprobar(d, t);
    faltan.replaceChildren(...m);
    faltan.hidden = !m.length;
    emitir.disabled = Boolean(m.length);
    if (enviar) enviar.disabled = Boolean(m.length);
  }

  // — guardar solo —
  async function guardar() {
    clearTimeout(guardando);
    if (!pendiente) return;
    pendiente = false;
    const d = leer();
    try {
      if (!f.id) {
        creando = creando || api("POST", doc.api, d);
        const nueva = await creando;
        f = { ...f, ...nueva };
        history.replaceState(null, "", `${doc.ruta}/${f.id}`);
        if (esPresupuesto) pintar();          // ya tiene número
      } else {
        const r = await api("PUT", `${doc.api}/${f.id}`, d);
        f = { ...f, ...r };
      }
      guardado.textContent = esPresupuesto ? "Guardado" : "Borrador guardado";
    } catch (err) {
      guardado.textContent = "";
      aviso(err.message, { tipo: "error" });
    }
  }
  function cambio() {
    pintar();
    pendiente = true;
    guardado.textContent = "Sin guardar";
    clearTimeout(guardando);
    guardando = setTimeout(guardar, 800);
  }

  emitir.addEventListener("click", () => ocupado(emitir, async () => {
    if (esPresupuesto) {
      if (!await confirmar({ titulo: "¿Convertirlo en factura?", peligro: false, boton: "Crear la factura",
        texto: "El presupuesto queda aceptado y se crea un borrador de factura con las mismas líneas. Lo revisas y lo emites cuando quieras." })) return;
      pendiente = true;
      await guardar();
      if (!f.id) return;
      try {
        const r = await api("POST", `/api/presupuestos/${f.id}/facturar`, {});
        aviso(`Presupuesto ${r.presupuesto.codigo} aceptado. Aquí tienes la factura en borrador.`);
        location.hash = `#/facturas/${r.factura.id}`;
      } catch (err) { aviso(err.message, { tipo: "error" }); }
      return;
    }
    if (!await confirmar({ titulo: "¿Emitir la factura?", peligro: false, boton: "Emitir",
      texto: "Se le dará el siguiente número de tu serie y se creará su registro VeriFactu. Una vez emitida no se puede cambiar ni borrar: si hay un error, se corrige con una rectificativa." })) return;
    pendiente = true;
    await guardar();
    if (!f.id) return;
    try {
      const emitida = await api("POST", `/api/facturas/${f.id}/emitir`, {});
      aviso(`Factura ${emitida.codigo} emitida.`);
      sessionStorage.setItem("sfactura:recien", String(emitida.id));
      location.hash = `#/facturas/${emitida.id}`;
      if (location.hash === `#/facturas/${emitida.id}`) window.dispatchEvent(new HashChangeEvent("hashchange"));
    } catch (err) { aviso(err.message, { tipo: "error" }); }
  }));
  const pdf = h("button.boton.boton-suave", { type: "button", onclick: async () => {
    pendiente = true;
    await guardar();
    if (f.id) window.open(`${doc.api}/${f.id}/pdf?ver=1`, "_blank", "noopener");
  } }, icono("ojo"), "PDF");
  const borrar = h("button.boton.boton-fantasma", { type: "button", onclick: async () => {
    if (!f.id) { location.hash = doc.ruta; return; }
    if (!await confirmar(esPresupuesto ? { titulo: "¿Borrar el presupuesto?", texto: "Se borra del todo. Si el cliente lo ha rechazado, puedes marcarlo como rechazado y guardarlo.", boton: "Borrar presupuesto" }
      : { titulo: "¿Borrar el borrador?", texto: "Aún no tiene número, así que se puede borrar sin dejar huecos.", boton: "Borrar borrador" })) return;
    clearTimeout(guardando);
    pendiente = false;
    await api("DELETE", `${doc.api}/${f.id}`).catch((err) => aviso(err.message, { tipo: "error" }));
    location.hash = doc.ruta;
  } }, icono("papelera"), f.id ? "Borrar" : "Descartar");
  // en un presupuesto: enviarlo y marcar si lo han rechazado
  const enviar = esPresupuesto ? h("button.boton.boton-suave", { type: "button", onclick: async () => {
    pendiente = true;
    await guardar();
    if (f.id) dialogoEnviar("presupuesto", f, (r) => { f = { ...f, ...r }; });
  } }, icono("correo"), "Enviar") : null;
  const rechazo = esPresupuesto ? h("button.boton.boton-fantasma", { type: "button", onclick: (e) => ocupado(e.currentTarget, async () => {
    pendiente = true;
    await guardar();
    if (!f.id) return;
    const nuevo = f.estado === "rechazado" ? "abierto" : "rechazado";
    f = { ...f, ...await api("PUT", `/api/presupuestos/${f.id}`, { estado: nuevo }) };
    aviso(nuevo === "rechazado" ? "Marcado como rechazado." : "Abierto otra vez.");
    rechazo.lastChild.textContent = f.estado === "rechazado" ? "Reabrir" : "Rechazado";
    bandaRechazado.hidden = f.estado !== "rechazado";
  }) }, icono(f.estado === "rechazado" ? "repetir" : "cerrar"), h("span", null, f.estado === "rechazado" ? "Reabrir" : "Rechazado")) : null;
  const bandaRechazado = h("div.banda", { hidden: f.estado !== "rechazado" }, icono("aviso"),
    h("span", null, "El cliente lo rechazó. Puedes cambiarlo y volver a enviarlo, o reabrirlo."));

  const formulario = h("form", { novalidate: true, onsubmit: (e) => e.preventDefault(), oninput: cambio, onchange: cambio },
    f.rectifica ? h("section.bloque", null, h("h2", null, `Rectifica la ${f.rectifica.codigo}`),
      h("p", { style: { color: "var(--tinta-2)", "font-size": "var(--t-s)" } }, "Las líneas van en negativo para anular lo facturado. Añade debajo las líneas correctas si hace falta."),
      campo("Motivo de la rectificación", motivo)) : null,
    h("section.bloque", null, h("h2", null, "Cliente"),
      h("div.elegir-cliente", null, campo("Nombre o razón social", cc.nombre), sugerencias), elegido,
      h("div.rejilla-2", null, campo("NIF / CIF", cc.nif), campo("Correo", cc.correo)),
      campo("Dirección", cc.direccion),
      h("div.rejilla-2", null, campo("Código postal", cc.cp), campo("Ciudad", cc.ciudad))),
    h("section.bloque", null, h("h2", null, "Conceptos"),
      h("div.linea.linea-cabeza", { "aria-hidden": "true" }, h("span", null, "Concepto"), h("span", null, "Cant."), h("span", null, "Precio"), h("span", null, "IVA"), h("span")),
      cuerpo,
      h("button.enlace", { type: "button", style: { "justify-self": "start" }, onclick: () => anadirLinea(undefined, true) }, "+ Añadir línea")),
    h("section.bloque", null, h("h2", null, "Fechas, impuestos y pago"),
      h("div.rejilla-2", null, campo(esPresupuesto ? "Fecha del presupuesto" : "Fecha de la factura", fecha), campo(doc.vence, vence)),
      h("div.rejilla-2", null, campo("Retención de IRPF", irpf, "Solo si facturas a empresas o profesionales."), campo("Forma de pago", formaPago)),
      formas, campoExencion, campo("Notas", notas)));

  pintarElegido();
  pintar();
  const nodo = h("div", null,
    h("a.volver", { href: doc.ruta }, icono("atras"), doc.lista),
    f.id ? null : h("div", null, ...barraFrase({ grande: false, modo })),
    esPresupuesto ? bandaRechazado : null,
    h("div.editor", null,
      h("div", null, formulario),
      h("div", null, papel,
        h("div.barra-emitir", null, h("div.total-grande", null, h("small", null, doc.total), totalGrande, guardado),
          // los botones van aparte: que cambie el texto de «guardado» no los mueve a mitad de un clic
          h("div.barra-acciones", null, borrar, rechazo, pdf, enviar, emitir)),
        faltan)));
  const titulo = esPresupuesto ? (f.codigo ? `Presupuesto ${f.codigo}` : "Presupuesto nuevo") : (f.id ? "Borrador" : "Factura nueva");
  return { nodo, titulo, salir: () => { if (pendiente) guardar(); } };
}

// ── una factura emitida ──────────────────────────────────────────────

function vistaEmitida(f) {
  const emisor = { ...estado.usuario.perfil, ...(f.emisor || {}) };
  const recien = sessionStorage.getItem("sfactura:recien") === String(f.id);
  sessionStorage.removeItem("sfactura:recien");
  const papel = hoja(f, emisor);
  if (!recien) papel.querySelector(".hf-sello")?.style.setProperty("animation", "none");

  const compartir = navigator.canShare ? h("button.boton.boton-suave", { type: "button", onclick: async () => {
    try {
      const r = await fetch(`/api/facturas/${f.id}/pdf`, { credentials: "same-origin" });
      const archivo = new File([await r.blob()], `factura-${f.codigo}.pdf`, { type: "application/pdf" });
      if (navigator.canShare({ files: [archivo] })) await navigator.share({ files: [archivo], title: `Factura ${f.codigo}` });
      else aviso("Este navegador no deja compartir archivos: descárgala.");
    } catch (err) { if (err.name !== "AbortError") aviso("No se ha podido compartir.", { tipo: "error" }); }
  } }, icono("compartir"), "Compartir") : null;

  const duplicar = h("button.boton.boton-suave", { type: "button", onclick: (e) => ocupado(e.currentTarget, async () => {
    const nueva = await api("POST", `/api/facturas/${f.id}/duplicar`, {});
    aviso("Copia creada como borrador, con fecha de hoy.");
    location.hash = `#/facturas/${nueva.id}`;
  }) }, icono("copiar"), "Duplicar");
  const rectificable = !["R1", "R4"].includes(f.tipo);
  const rectificar = rectificable ? h("button.boton.boton-fantasma", { type: "button", onclick: () => dialogoRectificar(f) }, icono("rectificar"), "Rectificar") : null;
  const repetir = rectificable ? h("button.boton.boton-fantasma", { type: "button", onclick: () => dialogoRepetir(f) }, icono("repetir"), "Repetir") : null;
  const envio = h("p.envio", { role: "status" });
  const pintarEnvio = () => {
    envio.hidden = !f.envio;
    if (f.envio) envio.replaceChildren(icono("correo", "peq"), `Enviada el ${fechaLarga(f.envio.en.slice(0, 10))} a ${f.envio.para.join(", ")}.`);
  };
  pintarEnvio();
  const enviar = h("button.boton.boton-suave", { type: "button", onclick: () => dialogoEnviar("factura", f, (r) => { f = r; pintarEnvio(); }) },
    icono("correo"), "Enviar");

  const t = f.totales;
  const datos = h("section.bloque", null,
    h("h2", null, h("span", null, `${TIPOS[f.tipo]} ${f.codigo}`), h("span.estado.emitida", null, "Emitida")),
    h("table.cuentas", null,
      h("tr", null, h("td", null, "Cliente"), h("td", { style: { "font-family": "var(--sans)" } }, f.cliente?.nombre || "—")),
      h("tr", null, h("td", null, "Fecha"), h("td", { style: { "font-family": "var(--sans)" } }, fechaLarga(f.fecha))),
      h("tr", null, h("td", null, "Base imponible"), h("td", null, euros(t.base))),
      h("tr", null, h("td", null, "IVA"), h("td", null, euros(t.cuota))),
      Number(t.irpf) ? h("tr", null, h("td", null, `Retención ${pct(t.irpf_tipo)} %`), h("td", null, euros(-Number(t.irpf)))) : null,
      h("tr.resultado", null, h("td", null, "Total"), h("td", null, euros(t.total)))),
    h("div.acciones-doc", null,
      h("a.boton.boton-principal", { href: `/api/facturas/${f.id}/pdf`, download: "" }, icono("descargar"), "Descargar PDF"), enviar, compartir, duplicar, repetir, rectificar),
    envio);

  const rectificaciones = (f.rectificada_por || []).length ? h("section.bloque", null, h("h2", null, "Rectificada"),
    h("p", { style: { "font-size": "var(--t-s)", color: "var(--tinta-2)" } }, "Esta factura tiene rectificativas: ",
      ...f.rectificada_por.map((id, i) => [i ? ", " : "", h("a", { href: `#/facturas/${id}` }, "ver la rectificativa")]))) : null;
  const origen = f.rectifica ? h("section.bloque", null, h("h2", null, "Rectifica"),
    h("p", { style: { "font-size": "var(--t-s)" } }, h("a", { href: `#/facturas/${f.rectifica.id}` }, `Factura ${f.rectifica.codigo}`), ` · ${f.rectifica.motivo || ""}`)) : null;

  const reg = f.registro || {};
  const vf = h("section.bloque", null, h("h2", null, "VeriFactu", h("small", { style: { "font-weight": 500, color: "var(--tinta-3)", "font-size": "var(--t-xs)" } }, `registro n.º ${reg.orden}`)),
    h("div.verifactu", null, h("img", { src: `/api/facturas/${f.id}/qr.svg`, alt: "Código QR tributario" }),
      h("div", null, h("p", null, "Huella encadenada a la factura anterior. Si alguien cambiara esta factura o quitara una del medio, la cadena se rompería."),
        h("p.huella", null, huellaPartida(reg.huella)), h("p.huella", null, `Generado ${reg.generado || ""}`))),
    h("p", { style: { "font-size": "var(--t-xs)", color: "var(--tinta-3)" } }, "Registro de prueba: sfactura no lo envía a la AEAT y el QR apunta a su entorno de pruebas."));

  const nodo = h("div", null,
    h("a.volver", { href: "#/facturas" }, icono("atras"), "Facturas"),
    h("div.editor", null, h("div", null, datos, bloqueCobro(f), origen, rectificaciones, vf), h("div", null, papel)));
  return { nodo, titulo: `Factura ${f.codigo}` };
}

// ── el cobro de una factura emitida ──────────────────────────────────

function bloqueCobro(f) {
  if (["R1", "R4"].includes(f.tipo)) return null;
  const caja = h("section.bloque.cobro");
  const pintar = () => {
    const chip = f.cobro ? h(`span.estado.cobro-${f.cobro}`, null, COBRO[f.cobro]) : h("span.estado.emitida", null, "Rectificada");
    caja.replaceChildren(h("h2", null, h("span", null, "Cobro"), chip));
    if (!f.cobro) {
      caja.append(h("p", null, "Una rectificativa la ha dejado a cero: no queda nada por cobrar."));
      return;
    }
    if (f.cobro === "cobrada") {
      caja.append(h("p", null, `Cobrada el ${fechaLarga(f.cobrada_en)}.`),
        h("button.boton.boton-fantasma.boton-peq", { type: "button", onclick: (e) => ocupado(e.currentTarget, async () => {
          f = await api("PUT", `/api/facturas/${f.id}/cobro`, { cobrada: false });
          aviso("Vuelve a estar por cobrar.");
          pintar();
        }) }, "No, aún no la han pagado"));
      return;
    }
    const fecha = h("input.entrada", { type: "date", name: "cobrada_en", value: hoyIso(), max: hoyIso(), min: f.fecha });
    const debe = Number(f.debe) !== Number(f.totales.total) ? ` (lo que queda tras las rectificativas)` : "";
    caja.append(
      h("p", null, `Te deben ${euros(f.debe)}${debe}`, f.vencimiento ? (f.cobro === "vencida" ? h("b.vencida", null, `. Venció el ${fechaLarga(f.vencimiento)}.`) : `. Vence el ${fechaLarga(f.vencimiento)}.`) : "."),
      h("form.cobrar", { onsubmit: (e) => {
        e.preventDefault();
        ocupado(e.submitter, async () => {
          try {
            f = await api("PUT", `/api/facturas/${f.id}/cobro`, { fecha: fecha.value });
            aviso(`Factura ${f.codigo} cobrada.`);
            pintar();
          } catch (err) { aviso(err.message, { tipo: "error" }); }
        });
      } }, campo("Fecha del cobro", fecha), h("button.boton.boton-suave", { type: "submit" }, icono("hecho"), "Marcar como cobrada")));
  };
  pintar();
  return caja;
}

// ── un presupuesto aceptado (ya es una factura) ──────────────────────

function vistaAceptado(p) {
  const papel = hoja(p, estado.usuario.perfil);
  papel.querySelector(".hf-sello")?.style.setProperty("animation", "none");
  const datos = h("section.bloque", null,
    h("h2", null, h("span", null, `Presupuesto ${p.codigo}`), h("span.estado.presupuesto-aceptado", null, "Aceptado")),
    h("p", null, "El cliente dijo que sí y se convirtió en factura. Para cambiar algo, cámbialo en la factura."),
    h("div.acciones-doc", null,
      p.factura_id ? h("a.boton.boton-principal", { href: `#/facturas/${p.factura_id}` }, icono("factura"), "Ver la factura") : null,
      h("a.boton.boton-suave", { href: `/api/presupuestos/${p.id}/pdf`, download: "" }, icono("descargar"), "PDF")));
  return { nodo: h("div", null, h("a.volver", { href: "#/presupuestos" }, icono("atras"), "Presupuestos"),
    h("div.editor", null, h("div", null, datos), h("div", null, papel))), titulo: `Presupuesto ${p.codigo}` };
}

// ── enviar por correo ────────────────────────────────────────────────

async function dialogoEnviar(tipo, f, alEnviar) {
  const d = $("#modal");
  const cfg = await api("GET", "/api/correo").catch(() => ({ configurado: false }));
  const perfil = estado.usuario.perfil;
  const nombreDoc = tipo === "factura" ? "la factura" : "el presupuesto";
  const total = f.totales?.total ?? f.total;
  const saludo = (f.cliente?.nombre || "").split(/\s+/)[0];
  const texto = [`Hola${saludo && !/\b(s\.?l|s\.?a)\b/i.test(f.cliente?.nombre || "") ? ` ${saludo}` : ""}:`, "",
    tipo === "factura"
      ? `Te adjunto la factura ${f.codigo} por ${euros(total)}${f.vencimiento ? `, con vencimiento el ${fechaLarga(f.vencimiento)}` : ""}.`
      : `Te adjunto el presupuesto ${f.codigo} por ${euros(total)}${f.vencimiento ? `. Es válido hasta el ${fechaLarga(f.vencimiento)}` : ""}.`,
    ...(tipo === "factura" && perfil.iban && /^transf/i.test(f.forma_pago || "") ? ["", `Puedes pagarla por transferencia a ${perfil.iban}.`] : []),
    "", "Un saludo,", perfil.nombre || estado.usuario.nombre || ""].join("\n");
  const asuntoBase = `${tipo === "factura" ? "Factura" : "Presupuesto"} ${f.codigo}${perfil.nombre ? ` · ${perfil.nombre}` : ""}`;
  const rutaPdf = `/api/${tipo === "factura" ? "facturas" : "presupuestos"}/${f.id}/pdf`;
  const pie = h("div.modal-botones");

  if (!cfg.configurado) {
    d.replaceChildren(h("form", { method: "dialog" },
      h("h2#modal-titulo", null, `Enviar ${nombreDoc}`),
      h("p", null, "Para enviarla desde sfactura, conecta antes tu correo en Ajustes: saldrá desde tu dirección y las respuestas te llegarán a ti."),
      h("p", null, "Mientras tanto, puedo abrir tu programa de correo con el mensaje escrito. El PDF se descarga a la vez: solo tienes que adjuntarlo."),
      h("div.modal-botones", null,
        h("button.boton.boton-fantasma", { value: "no" }, "Cancelar"),
        h("a.boton.boton-suave", { href: "#/ajustes", onclick: () => d.close() }, "Conectar mi correo"),
        h("button.boton.boton-principal", { value: "si", type: "button", onclick: () => {
          descargar(rutaPdf);
          const para = f.cliente?.correo || "";
          location.href = `mailto:${encodeURIComponent(para)}?subject=${encodeURIComponent(asuntoBase)}&body=${encodeURIComponent(texto)}`;
          d.close();
        } }, icono("correo"), "Abrir mi correo"))));
    d.showModal();
    return;
  }

  const para = h("input.entrada", { type: "email", name: "para", multiple: true, required: true, value: f.cliente?.correo || "", autocomplete: "email" });
  const asunto = h("input.entrada", { name: "asunto", value: asuntoBase, maxlength: 160 });
  const mensaje = h("textarea.entrada", { name: "mensaje", rows: 8, maxlength: 4000 }, texto);
  const error = h("p.aviso-form", { role: "alert", hidden: true });
  const boton = h("button.boton.boton-principal", { value: "si", type: "submit" }, icono("correo"), "Enviar");
  pie.append(h("button.boton.boton-suave", { value: "no", formnovalidate: true }, "Cancelar"), boton);
  const form = h("form", { method: "dialog", novalidate: true },
    h("h2#modal-titulo", null, `Enviar ${nombreDoc} ${f.codigo}`),
    h("p", null, `Sale desde ${cfg.remitente}, con el PDF adjunto.`),
    campo("Para", para, "Hasta 3 direcciones, separadas por comas."), campo("Asunto", asunto), campo("Mensaje", mensaje), error, pie);
  form.addEventListener("submit", (e) => {
    if (e.submitter?.value !== "si") return;
    e.preventDefault();
    if (!para.value.trim()) { error.textContent = "¿A qué dirección la envío?"; error.hidden = false; para.focus(); return; }
    ocupado(boton, async () => {
      try {
        const r = await api("POST", `${rutaPdf.replace(/\/pdf$/, "")}/enviar`, { para: para.value, asunto: asunto.value, mensaje: mensaje.value });
        d.close();
        aviso(`Enviado a ${para.value.trim()}.`);
        alEnviar?.(r);
      } catch (err) { error.textContent = err.message; error.hidden = false; }
    });
  });
  d.replaceChildren(form);
  d.showModal();
  (para.value ? mensaje : para).focus();
}

// ── repetir una factura ──────────────────────────────────────────────

function sumarPeriodo(iso, meses, dia) {
  const [a, m] = iso.split("-").map(Number);
  const total = m - 1 + meses;
  const anio = a + Math.floor(total / 12);
  const mes = (total % 12) + 1;
  const ultimo = new Date(Date.UTC(anio, mes, 0)).getUTCDate();
  return `${anio}-${String(mes).padStart(2, "0")}-${String(Math.min(dia, ultimo)).padStart(2, "0")}`;
}

function dialogoRepetir(f) {
  const d = $("#modal");
  const MESES = { mes: 1, trimestre: 3, año: 12 };
  const dia = Number(f.fecha.slice(8, 10));
  const cada = h("select.entrada", { name: "cada" }, h("option", { value: "mes" }, "Cada mes"), h("option", { value: "trimestre" }, "Cada trimestre"), h("option", { value: "año" }, "Cada año"));
  const proxima = h("input.entrada", { type: "date", name: "proxima", min: hoyIso() });
  const calcularProxima = () => {
    let p = sumarPeriodo(f.fecha, MESES[cada.value], dia);
    while (p <= hoyIso()) p = sumarPeriodo(p, MESES[cada.value], dia);
    proxima.value = p;
  };
  cada.addEventListener("change", calcularProxima);
  calcularProxima();
  const error = h("p.aviso-form", { role: "alert", hidden: true });
  const mes = nombreMes(Number(f.fecha.slice(5, 7)));
  const conMes = (f.lineas || []).some((ln) => new RegExp(`\\b${mes}\\b`, "i").test(ln.concepto));
  const form = h("form", { method: "dialog", novalidate: true },
    h("h2#modal-titulo", null, `Repetir la ${f.codigo}`),
    h("p", null, `En cada fecha se prepara un borrador con el mismo cliente y las mismas líneas para ${f.cliente?.nombre || "este cliente"}. Lo revisas y lo emites tú: nunca se emite sola.`),
    conMes ? h("p", null, `Donde un concepto dice «${mes}», cada factura pondrá su mes.`) : null,
    h("div.rejilla-2", null, campo("Se repite", cada), campo("Próxima", proxima)), error,
    h("div.modal-botones", null, h("button.boton.boton-suave", { value: "no", formnovalidate: true }, "Cancelar"),
      h("button.boton.boton-principal", { value: "si", type: "submit" }, icono("repetir"), "Repetir")));
  form.addEventListener("submit", async (e) => {
    if (e.submitter?.value !== "si") return;
    e.preventDefault();
    try {
      const r = await api("POST", "/api/recurrentes", { factura_id: f.id, cada: cada.value, proxima: proxima.value });
      d.close();
      aviso(`Hecho: ${r.cada_texto}. La próxima se preparará el ${fechaLarga(r.proxima)}.`);
    } catch (err) { error.textContent = err.message; error.hidden = false; }
  });
  d.replaceChildren(form);
  d.showModal();
  cada.focus();
}

function dialogoRectificar(f) {
  const d = $("#modal");
  const motivo = h("input.entrada", { name: "motivo", required: true, maxlength: 300, placeholder: "Por ejemplo: el precio de la segunda línea era 35 €" });
  const causa = h("select.entrada", { name: "causa" }, h("option", { value: "error" }, "Un error en la factura (R1)"), h("option", { value: "otra" }, "Otra causa: devolución, descuento posterior… (R4)"));
  const aviso_ = h("p.aviso-form", { hidden: true, role: "alert" });
  const form = h("form", { method: "dialog", novalidate: true },
    h("h2#modal-titulo", null, `Rectificar la ${f.codigo}`),
    h("p", null, "Se crea un borrador de rectificativa con las mismas líneas en negativo. Así anulas lo facturado y añades lo correcto. Tendrá su propia numeración (serie R)."),
    campo("Motivo", motivo), campo("Causa", causa), aviso_,
    h("div.modal-botones", null, h("button.boton.boton-suave", { value: "no", formnovalidate: true }, "Cancelar"),
      h("button.boton.boton-principal", { value: "si", type: "submit" }, "Crear rectificativa")));
  form.addEventListener("submit", async (e) => {
    if (e.submitter?.value !== "si") return;
    e.preventDefault();
    if (!motivo.value.trim()) { aviso_.textContent = "Explica el motivo."; aviso_.hidden = false; motivo.focus(); return; }
    try {
      const r = await api("POST", `/api/facturas/${f.id}/rectificar`, { motivo: motivo.value.trim(), causa: causa.value });
      d.close();
      location.hash = `#/facturas/${r.id}`;
    } catch (err) { aviso_.textContent = err.message; aviso_.hidden = false; }
  });
  d.replaceChildren(form);
  d.showModal();
  motivo.focus();
}
