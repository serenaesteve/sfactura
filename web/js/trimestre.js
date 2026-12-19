// El trimestre: lo que ha salido (facturas) por encima de la línea, lo que ha entrado (gastos) por debajo,
// y lo que toca pagar en el 303 y el 130.
import { CATEGORIAS, api, euros, fechaCorta, fechaLarga, h, hoyIso, icono, nombreMes } from "./util.js";
import * as estado from "./estado.js";

const ORDINAL = ["", "1.er", "2.º", "3.er", "4.º"];
const PLAZO = { 1: "del 1 al 20 de abril", 2: "del 1 al 20 de julio", 3: "del 1 al 20 de octubre", 4: "del 1 al 30 de enero" };

export async function vistaTrimestre(anio, trim) {
  const hoy = hoyIso();
  anio = anio || Number(hoy.slice(0, 4));
  trim = trim || Math.floor((Number(hoy.slice(5, 7)) - 1) / 3) + 1;
  const r = await api("GET", `/api/resumen?anio=${anio}&t=${trim}`);

  const anterior = trim === 1 ? [anio - 1, 4] : [anio, trim - 1];
  const siguiente = trim === 4 ? [anio + 1, 1] : [anio, trim + 1];
  const futuro = siguiente[0] * 10 + siguiente[1] > Number(hoy.slice(0, 4)) * 10 + Math.floor((Number(hoy.slice(5, 7)) - 1) / 3) + 1;
  const ir = ([a, t]) => () => { location.hash = `#/trimestre/${a}/${t}`; };

  const cabeza = h("div.vista-cabeza", null,
    h("div", null,
      h("h1", null, `${ORDINAL[trim]} trimestre de ${anio}`),
      h("p.sub", null, `Del 1 de ${nombreMes(trim * 3 - 2)} al ${trim === 1 || trim === 4 ? 31 : 30} de ${nombreMes(trim * 3)} · `,
        `los modelos se presentan ${PLAZO[trim]}${trim === 4 ? ` de ${anio + 1}` : ""}`)),
    h("div.acciones", null,
      h("div.selector-trimestre", { role: "group", "aria-label": "Cambiar de trimestre" },
        h("button", { type: "button", onclick: ir(anterior), "aria-label": "Trimestre anterior" }, icono("atras", "peq")),
        h("span", null, `${trim}T ${anio}`),
        h("button", { type: "button", onclick: ir(siguiente), disabled: futuro, "aria-label": "Trimestre siguiente" }, icono("adelante", "peq"))),
      h("a.boton.boton-suave", { href: `/api/libro.xlsx?anio=${anio}&t=${trim}`, download: "" }, icono("descargar"), "Libro del trimestre")));

  const bandas = [];
  if (!estado.completo.ok) {
    bandas.push(h("div.banda.revisar", null, icono("aviso"),
      h("span", null, "Te faltan datos fiscales (", estado.completo.faltan.join(", "), ") para poder emitir facturas."),
      h("a.boton.boton-suave.boton-peq", { href: "#/ajustes" }, "Completarlos")));
  }
  if (r.pendientes) {
    bandas.push(h("div.banda.revisar", null, icono("gasto"),
      h("span", null, r.pendientes === 1 ? "Hay 1 gasto sin confirmar: no cuenta en el trimestre hasta que lo revises."
        : `Hay ${r.pendientes} gastos sin confirmar: no cuentan en el trimestre hasta que los revises.`),
      h("a.boton.boton-suave.boton-peq", { href: "#/gastos" }, "Revisarlos")));
  }

  const pc = r.por_cobrar;
  if (pc?.n) {
    bandas.push(h(`div.banda${pc.vencidas ? ".revisar" : ""}`, null, icono(pc.vencidas ? "aviso" : "cobro"),
      h("span", null, `Te deben ${euros(pc.total)} de ${pc.n === 1 ? "1 factura" : `${pc.n} facturas`}`,
        pc.vencidas ? `, ${pc.vencidas === 1 ? "1 ya vencida" : `${pc.vencidas} ya vencidas`} (${euros(pc.total_vencido)}).` : "."),
      h("a.boton.boton-suave.boton-peq", { href: "#/facturas" }, "Ver facturas")));
  }

  const m130 = r.modelo_130;
  const res303 = Number(r.resultado_303);
  const cifras = h("section.cifras", { "aria-label": "Cifras del trimestre" },
    h("div.cifra.sale", null, h("span.etiqueta", null, h("i.marca-color"), "Ha salido"), h("b.valor", null, euros(r.ingresos)),
      h("span.nota", null, "facturado, sin IVA")),
    h("div.cifra.entra", null, h("span.etiqueta", null, h("i.marca-color"), "Ha entrado"), h("b.valor", null, euros(r.gastos)),
      h("span.nota", null, "en gastos deducibles")),
    h("div.cifra", null, h("span.etiqueta", null, res303 >= 0 ? "IVA a pagar" : "IVA a compensar"), h("b.valor", null, euros(Math.abs(res303))),
      h("span.nota", null, "modelo 303")),
    h("div.cifra.destacada", null, h("span.etiqueta", null, "IRPF a ingresar"), h("b.valor", null, euros(m130.a_ingresar)),
      h("span.nota", null, "modelo 130, 20 % del rendimiento")));

  const nodo = h("div", null, cabeza, ...bandas, cifras, rio(r, anio, trim),
    h("div.modelos", null, ficha303(r), ficha130(m130, trim), fichaCategorias(r)));
  return { nodo, titulo: `${trim}T ${anio}` };
}

const mayuscula = (t) => t.charAt(0).toUpperCase() + t.slice(1);

function rio(r, anio, trim) {
  const inicio = Date.UTC(anio, trim * 3 - 3, 1);
  const fin = Date.UTC(anio, trim * 3, 1);
  const pos = (iso) => ((Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10)) + 43200000 - inicio) / (fin - inicio)) * 100;
  const max = Math.max(1, ...r.linea.map((x) => Math.abs(Number(x.importe))));
  const arriba = h("div.rio-mitad.arriba");
  const abajo = h("div.rio-mitad.abajo");
  const lienzo = h("div.rio-lienzo", null, arriba, h("div.rio-eje"), abajo);
  for (let m = 0; m < 3; m++) {
    const iso = `${anio}-${String(trim * 3 - 2 + m).padStart(2, "0")}-01`;
    lienzo.append(h("div.rio-mes", { style: { left: `${pos(iso) - (100 / 92) * 0.5}%` } }, h("span", null, mayuscula(nombreMes(trim * 3 - 2 + m)))));
  }
  const hoy = hoyIso();
  if (hoy >= `${anio}-${String(trim * 3 - 2).padStart(2, "0")}-01` && pos(hoy) <= 100) lienzo.append(h("div.rio-hoy", { style: { left: `${pos(hoy)}%` } }));

  const burbuja = h("div.burbuja", { hidden: true, role: "tooltip" });
  const usados = {};
  r.linea.forEach((x, i) => {
    const clave = `${x.tipo}${x.fecha}`;
    const desfase = (usados[clave] = (usados[clave] ?? -1) + 1) * 10;
    const alto = Math.max(4, (Math.abs(Number(x.importe)) / max) * 96);
    const texto = x.tipo === "factura" ? `${x.codigo} · ${x.titulo}` : `${x.titulo} · ${CATEGORIAS[x.categoria] || "Gasto"}`;
    const marca = h("button.rio-marca", {
      type: "button", "aria-label": `${fechaCorta(x.fecha)}: ${texto}, ${euros(x.importe)}`,
      style: { left: `calc(${pos(x.fecha)}% + ${desfase}px)`, height: `${alto}%`, "animation-delay": `${i * 25}ms` },
      onclick: () => { location.hash = x.tipo === "factura" ? `#/facturas/${x.id}` : `#/gastos/${x.id}`; },
    });
    const ver = () => {
      burbuja.replaceChildren(h("div", null, fechaLarga(x.fecha)), h("div", null, texto), h("b", null, euros(x.importe)));
      burbuja.hidden = false;
      const c = marca.getBoundingClientRect();
      burbuja.style.left = `${Math.min(window.innerWidth - 270, Math.max(8, c.left - 20))}px`;
      burbuja.style.top = `${x.tipo === "factura" ? c.top - 72 : c.bottom + 8}px`;
    };
    marca.addEventListener("mouseenter", ver);
    marca.addEventListener("focus", ver);
    marca.addEventListener("mouseleave", () => { burbuja.hidden = true; });
    marca.addEventListener("blur", () => { burbuja.hidden = true; });
    (x.tipo === "factura" ? arriba : abajo).append(marca);
  });
  if (!r.linea.length) {
    lienzo.append(h("div.rio-vacio", null, h("p", null, "Aún no hay nada en este trimestre. Emite una factura o sube un tique y aparecerá aquí, en su día.")));
  }
  return h("section.rio", { "aria-labelledby": "rio-titulo" },
    h("div.rio-cabeza", null, h("h2#rio-titulo", null, "Día a día"),
      h("div.rio-leyenda", null, h("span", null, "Facturas (sale)"), h("span.entra", null, "Gastos (entra)"))),
    lienzo, burbuja);
}

function fila(texto, valor, { clase, nota } = {}) {
  return h(`tr${clase ? "." + clase : ""}`, null, h("td", null, texto, nota ? h("small", null, nota) : null), h("td", null, euros(valor)));
}

function ficha303(r) {
  const t = h("table.cuentas");
  if (!r.repercutido.length && !r.soportado.length) t.append(fila("Sin facturas ni gastos", 0));
  for (const x of r.repercutido) t.append(fila(`IVA repercutido al ${x.tipo.replace(".", ",")} %`, x.cuota, { nota: `sobre ${euros(x.base)}` }));
  for (const x of r.soportado) t.append(fila(`IVA soportado al ${x.tipo.replace(".", ",")} %`, x.cuota, { clase: "resta", nota: `sobre ${euros(x.base)}` }));
  const res = Number(r.resultado_303);
  t.append(fila(res >= 0 ? "Resultado: a ingresar" : "Resultado: a compensar", Math.abs(res), { clase: "resultado" }));
  return h("section.ficha", null, h("h2", null, "IVA del trimestre", h("small", null, "modelo 303")), t,
    h("p.pie", null, "Solo cuentan los gastos confirmados. El IVA de los tiques sin tu NIF no se deduce."));
}

function ficha130(m, trim) {
  const t = h("table.cuentas", null,
    fila("Ingresos del año hasta ahora", m.ingresos),
    fila("Gastos deducibles del año", m.gastos, { clase: "resta" }),
    fila("Rendimiento", m.rendimiento),
    fila("20 % del rendimiento", m.bruto),
    fila("Retenciones que te han hecho", m.retenciones, { clase: "resta" }));
  if (trim > 1) t.append(fila("Pagado en trimestres anteriores", m.pagos_anteriores, { clase: "resta" }));
  t.append(fila("Resultado: a ingresar", m.a_ingresar, { clase: "resultado" }));
  return h("section.ficha", null, h("h2", null, "Pago fraccionado del IRPF", h("small", null, "modelo 130")), t,
    h("p.pie", null, "Estimación directa, acumulada desde enero. Es orientativo: revísalo con tu gestoría antes de presentarlo."));
}

function fichaCategorias(r) {
  const max = Math.max(1, ...r.categorias.map((c) => Number(c.base)));
  const lista = h("ul.barras");
  for (const c of r.categorias.slice(0, 7)) {
    lista.append(h("li", null, h("div.fila", null, h("span", null, CATEGORIAS[c.categoria] || c.categoria), h("span.importe", null, euros(c.base))),
      h("div.barra", null, h("i", { style: { width: `${(Number(c.base) / max) * 100}%` } }))));
  }
  return h("section.ficha", null, h("h2", null, "En qué se va", h("small", null, "gastos por categoría")),
    r.categorias.length ? lista : h("p.pie", null, "Cuando confirmes gastos, aquí verás en qué se va el dinero."));
}
