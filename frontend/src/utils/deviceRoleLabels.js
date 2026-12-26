import { resolveRoleKey } from './deviceRoleKey';
import { roleLabel } from './deviceRoleLabelText';

export function roleLabelFor(device, catalog) {
  return roleLabel(resolveRoleKey(device, catalog), catalog);
}
