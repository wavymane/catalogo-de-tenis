"use client";

import { createContext, useContext, useState, type ReactNode } from "react";
import type { Category } from "@/types/product";

type Filter = Category | "Todos";
export type SizeFilter = { mode: "all" } | { mode: "exact"; size: number } | { mode: "range"; from: number; to: number };
const FilterContext = createContext<{
  filter: Filter; setFilter: (value: Filter) => void;
  brand: string; setBrand: (value: string) => void;
  query: string; setQuery: (value: string) => void;
  sizeFilter: SizeFilter; setSizeFilter: (value: SizeFilter) => void;
} | null>(null);

export function matchesSizes(available: number[], selection: SizeFilter) {
  if (selection.mode === "all") return true;
  if (selection.mode === "exact") return available.includes(selection.size);
  return available.some(size => size >= selection.from && size <= selection.to);
}

export function CategoryProvider({ children }: { children: ReactNode }) {
  const [filter, setFilter] = useState<Filter>("Todos");
  const [brand, setBrand] = useState("");
  const [query, setQuery] = useState("");
  const [sizeFilter, setSizeFilter] = useState<SizeFilter>({ mode: "all" });
  return <FilterContext.Provider value={{ filter, setFilter, sizeFilter, setSizeFilter, brand, setBrand, query, setQuery }}>{children}</FilterContext.Provider>;
}

export function useCategory() {
  const context = useContext(FilterContext);
  if (!context) throw new Error("Missing CategoryProvider");
  return context;
}

export default function CategoryFilter({ inFilterBar = false }: { inFilterBar?: boolean }) {
  const { filter, setFilter } = useCategory();
  const options: Filter[] = ["Todos", "Mujer", "Hombre", "Unisex", "Niños"];
  const select = <select aria-label={inFilterBar ? undefined : "Filtrar modelos por categoría"} value={filter}
    onChange={event => {
      const next = options.find(option => option === event.target.value);
      if (next) setFilter(next);
      if (!inFilterBar) document.getElementById("modelos")?.scrollIntoView();
    }}
    className={inFilterBar ? "mt-1 block w-full rounded-lg border border-neutral-400 bg-white px-3 py-2" :
      "absolute top-1/2 right-0.5 -translate-y-1/2 rounded-full border border-neutral-300 bg-white px-2 py-1 text-sm"}>
    {options.map(option => <option key={option}>{option}</option>)}
  </select>;
  return inFilterBar ? <label>Categoría{select}</label> : select;
}
