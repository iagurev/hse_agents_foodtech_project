import { useEffect, useState } from 'react';
import { api, errorText, type StockProduct } from './api';

export function useProductSearch(query: string) {
  const [matches, setMatches] = useState<StockProduct[]>();
  const [searchError, setSearchError] = useState('');
  useEffect(() => {
    setMatches(undefined);
    setSearchError('');
    if (!query.trim()) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api<StockProduct[]>(
        '/products/search?q=' + encodeURIComponent(query.trim()),
        'GET',
        undefined,
        controller.signal,
      )
        .then(setMatches)
        .catch((e) => {
          if (!controller.signal.aborted) setSearchError(errorText(e));
        });
    }, 250);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [query]);
  return { matches, searchError };
}
