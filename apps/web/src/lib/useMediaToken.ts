"use client";

import { useEffect, useState } from "react";
import { getMediaToken, startMediaTokenRefresh, subscribeMediaToken } from "./api";

/**
 * Keeps a short-lived media token fresh and re-renders the caller when it changes, so
 * <video>/<img> URLs built with withMediaToken() pick it up. A no-op when not signed in.
 */
export function useMediaToken(): string | null {
  const [token, setToken] = useState<string | null>(getMediaToken());
  useEffect(() => {
    const unsubscribe = subscribeMediaToken(() => setToken(getMediaToken()));
    void startMediaTokenRefresh();
    return unsubscribe;
  }, []);
  return token;
}
