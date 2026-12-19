// La agenda de clientes: se llena sola al emitir y se puede editar aquí.
import { $, api, aviso, campo, confirmar, h, icono, nifValido } from "./util.js";

const CAMPOS = [["nombre", "Nombre o razón social", "organization"], ["nif", "NIF / CIF"], ["direccion", "Dirección", "street-address"],
  ["cp", "Código postal", "postal-code"], ["ciudad", "Ciudad", "address-level2"], ["provincia", "Provincia", "address-level1"],
  ["pais", "País", "country-name"], ["correo", "Correo", "email"]];

export async function vistaClientes() {
  let { clientes } = await api("GET", "/api/clientes");
  let busca = "";
  const agenda = h("div");
  function pintar() {
    const vis = clientes.filter((c) => !busca || `${c.nombre} ${c.nif} ${c.ciudad}`.toLowerCase().includes(busca))
      .sort((a, b) => a.nombre.localeCompare(b.nombre, "es"));
    if (!clientes.length) {
      agenda.replaceChildren(h("div.registro", null, h("div.vacio", null, h("h2", null, "Tu agenda está vacía"),
        h("p", null, "Cada cliente nuevo al que factures se guarda aquí solo. También puedes añadirlo ahora."))));
      return;
    }
    agenda.replaceChildren(h("div.agenda", null, vis.map((c) => h("button.contacto", { type: "button", onclick: () => editar(c) },
      h("b", null, c.nombre), h("span.mono", null, c.nif || "Sin NIF"), h("small", null, [c.ciudad, c.correo].filter(Boolean).join(" · ") || "Sin dirección")))));
  }
  async function editar(c) {
    const r = await dialogoCliente(c);
    if (!r) return;
    ({ clientes } = await api("GET", "/api/clientes"));
    pintar();
  }
  pintar();
  const cabeza = h("div.vista-cabeza", null,
    h("div", null, h("h1", null, "Clientes"), h("p.sub", null, "A quién facturas. Al escribir una factura se autocompletan.")),
    h("div.acciones", null, h("button.boton.boton-suave", { type: "button", onclick: () => editar(null) }, icono("mas"), "Añadir cliente")));
  const buscador = h("div.herramientas", null, h("label.buscador", { style: { "margin-left": 0 } }, icono("buscar"), h("span.oculto", null, "Buscar clientes"),
    h("input.entrada", { type: "search", placeholder: "Buscar por nombre, NIF o ciudad", oninput: (e) => { busca = e.target.value.toLowerCase(); pintar(); } })));
  return { nodo: h("div", null, cabeza, buscador, agenda), titulo: "Clientes" };
}

export function dialogoCliente(c) {
  const d = $("#modal");
  const controles = Object.fromEntries(CAMPOS.map(([k, , auto]) => [k, h(`input.entrada${k === "nif" ? ".mono" : ""}`, { name: k, value: c?.[k] || "", autocomplete: auto || "off", type: k === "correo" ? "email" : "text" })]));
  const error = h("p.aviso-form", { role: "alert", hidden: true });
  const borrar = c ? h("button.boton.boton-fantasma.izq", { type: "button", onclick: async () => {
    d.close();
    if (!await confirmar({ titulo: `¿Borrar a ${c.nombre}?`, texto: "Sus facturas emitidas no cambian: llevan una copia de sus datos.", boton: "Borrar cliente" })) return;
    await api("DELETE", `/api/clientes/${c.id}`).catch((err) => aviso(err.message, { tipo: "error" }));
    resolver(true);
  } }, icono("papelera"), "Borrar") : null;
  const form = h("form", { method: "dialog", novalidate: true },
    h("h2#modal-titulo", null, c ? c.nombre : "Cliente nuevo"),
    campo("Nombre o razón social", controles.nombre),
    h("div.rejilla-2", null, campo("NIF / CIF", controles.nif), campo("Correo", controles.correo)),
    campo("Dirección", controles.direccion),
    h("div.rejilla-2", null, campo("Código postal", controles.cp), campo("Ciudad", controles.ciudad)),
    h("div.rejilla-2", null, campo("Provincia", controles.provincia), campo("País", controles.pais)),
    error,
    h("div.modal-botones", null, borrar, h("button.boton.boton-suave", { value: "no", formnovalidate: true }, "Cancelar"),
      h("button.boton.boton-principal", { value: "si" }, c ? "Guardar" : "Añadir")));
  let resolver;
  const promesa = new Promise((ok) => { resolver = ok; });
  form.addEventListener("submit", async (e) => {
    if (e.submitter?.value !== "si") { resolver(false); return; }
    e.preventDefault();
    const datos = Object.fromEntries(new FormData(form));
    if (datos.nif && !nifValido(datos.nif) && !/^[A-Z]{2}[A-Z0-9]{4,14}$/i.test(datos.nif.replace(/\s/g, ""))) {
      error.textContent = "Ese NIF no es válido: revisa la letra o el dígito de control.";
      error.hidden = false;
      controles.nif.focus();
      return;
    }
    try {
      await api(c ? "PUT" : "POST", c ? `/api/clientes/${c.id}` : "/api/clientes", datos);
      d.close();
      aviso(c ? "Cliente guardado." : "Cliente añadido.");
      resolver(true);
    } catch (err) { error.textContent = err.message; error.hidden = false; }
  });
  d.addEventListener("close", () => resolver(false), { once: true });
  d.replaceChildren(form);
  d.showModal();
  controles.nombre.focus();
  return promesa;
}
