// Lo que comparten las vistas: la persona, su perfil y la cola de lecturas.
import { api } from "./util.js";

export let usuario = null;
export let completo = { ok: false, faltan: [] };

export function ponerUsuario(u, c) {
  usuario = u;
  if (c) completo = c;
}
export function ponerPerfil(perfil, c) {
  usuario.perfil = perfil;
  if (c) completo = c;
}

export async function contarPendientes() {
  try {
    const { gastos } = await api("GET", "/api/gastos");
    const n = gastos.filter((g) => g.estado !== "confirmado").length;
    document.dispatchEvent(new CustomEvent("sfactura:pendientes", { detail: n }));
    return gastos;
  } catch {
    return null;
  }
}
