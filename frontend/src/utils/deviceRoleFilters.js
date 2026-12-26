import { FALLBACK_ROLES } from './deviceRoleCatalog';

export function rolesForFamily(catalog, family) {
  const roles = catalog?.roles?.length ? catalog.roles : FALLBACK_ROLES;
  if (!family) return roles;
  const filtered = roles.filter((r) =>
    Object.prototype.hasOwnProperty.call(r.platforms || {}, family)
  );
  return filtered.length ? filtered : roles;
}
