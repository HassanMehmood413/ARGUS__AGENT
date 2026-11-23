import { type ClassValue, clsx } from "clsx";
import { twMerge } from "tailwind-merge";

/** Joins class names; later Tailwind classes win over earlier ones (as Magic UI expects). */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}
