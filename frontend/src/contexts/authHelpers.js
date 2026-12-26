export function normalizeUser(data) {
  // Prefer the canonical role returned by the backend; only fall back when the
  // claim is missing.
  let role = data.role;
  if (!role) {
    role = data.is_admin ? 'Admin' : 'Technician';
  }

  return {
    username: data.username,
    email: data.email,
    isAdmin: data.is_admin,
    fullName: data.full_name,
    role,
    tenantId: data.tenant_id,
  };
}

export function loginErrorMessage(err) {
  const errorDetail = err?.response?.data?.detail;
  if (typeof errorDetail === 'string') return errorDetail;
  return err?.message || 'Invalid credentials. Please try again.';
}
