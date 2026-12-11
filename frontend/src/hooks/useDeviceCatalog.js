import { useEffect, useState } from 'react';
import api from '@/services/api';

// The catalog is versioned and cached by ETag on the backend; here it is
// fetched once per app lifetime so the many components that render role
// labels do not each issue a request.
let catalogPromise = null;
let cachedCatalog = null;

export default function useDeviceCatalog() {
  const [catalog, setCatalog] = useState(cachedCatalog);

  useEffect(() => {
    let cancelled = false;
    if (cachedCatalog) {
      setCatalog(cachedCatalog);
      return;
    }
    if (!catalogPromise) {
      catalogPromise = api
        .getDeviceCatalog()
        .then((data) => {
          cachedCatalog = data;
          return data;
        })
        .catch(() => null);
    }
    catalogPromise.then((data) => {
      if (!cancelled) setCatalog(data);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return catalog;
}
