import { createContext, useContext } from "react";

import type { UserOut } from "./types";

export type User = UserOut;
export const UserCtx = createContext<{ user: User | null; meta: any; summary: any; refresh: () => void }>({
  user: null,
  meta: null,
  summary: null,
  refresh: () => {},
});
export const useUser = () => useContext(UserCtx);
export const can = (u: User | null, role: "analyst" | "approver") =>
  !!u && (role === "analyst" ? u.role === "analyst" || u.role === "approver" : u.role === "approver");
