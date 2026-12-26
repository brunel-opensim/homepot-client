import { AuthContext } from './AuthContextDef';
import { useAuthSession } from './useAuthSession';

function AuthProvider({ children }) {
  const value = useAuthSession();

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export default AuthProvider;
