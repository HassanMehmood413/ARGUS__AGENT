/*
 * Magic UI — Shimmer Button (https://magicui.design/docs/components/shimmer-button).
 * MIT License, see LICENSE.md in this folder.
 *
 * Changed here: adds ShimmerLink, the same look as a real link (react-router), for
 * navigation: a button inside a link is not valid HTML. The layers are shared.
 */
import React, { type ComponentPropsWithoutRef, type CSSProperties, type ReactNode } from "react";
import { Link, type LinkProps } from "react-router-dom";

import { cn } from "@/lib/utils";

interface ShimmerStyle {
  shimmerColor?: string;
  shimmerSize?: string;
  borderRadius?: string;
  shimmerDuration?: string;
  background?: string;
}

export interface ShimmerButtonProps extends ComponentPropsWithoutRef<"button">, ShimmerStyle {
  className?: string;
  children?: ReactNode;
}

export interface ShimmerLinkProps extends Omit<LinkProps, "style">, ShimmerStyle {
  className?: string;
  children?: ReactNode;
}

function shimmerStyle({
  shimmerColor = "#ffffff",
  shimmerSize = "0.05em",
  shimmerDuration = "3s",
  borderRadius = "100px",
  background = "rgba(0, 0, 0, 1)",
}: ShimmerStyle): CSSProperties {
  return {
    "--spread": "90deg",
    "--shimmer-color": shimmerColor,
    "--radius": borderRadius,
    "--speed": shimmerDuration,
    "--cut": shimmerSize,
    "--bg": background,
  } as CSSProperties;
}

const SHIMMER_CLASSES = cn(
  "group relative z-0 flex cursor-pointer items-center justify-center overflow-hidden [border-radius:var(--radius)] border border-white/10 px-6 py-3 whitespace-nowrap text-white [background:var(--bg)]",
  "transform-gpu transition-transform duration-300 ease-in-out active:translate-y-px",
);

function ShimmerLayers({ children }: { children?: ReactNode }) {
  return (
    <>
      {/* spark container */}
      <div
        aria-hidden="true"
        className={cn("-z-30 blur-[2px]", "@container-[size] absolute inset-0 overflow-visible")}
      >
        {/* spark */}
        <div className="animate-shimmer-slide absolute inset-0 aspect-[1] h-[100cqh] rounded-none [mask:none]">
          {/* spark before */}
          <div className="animate-spin-around absolute -inset-full w-auto [translate:0_0] rotate-0 [background:conic-gradient(from_calc(270deg-(var(--spread)*0.5)),transparent_0,var(--shimmer-color)_var(--spread),transparent_var(--spread))]" />
        </div>
      </div>
      {children}

      {/* Highlight */}
      <div
        aria-hidden="true"
        className={cn(
          "absolute inset-0 size-full",

          "rounded-2xl px-4 py-1.5 text-sm font-medium shadow-[inset_0_-8px_10px_#ffffff1f]",

          // transition
          "transform-gpu transition-all duration-300 ease-in-out",

          // on hover
          "group-hover:shadow-[inset_0_-6px_10px_#ffffff3f]",

          // on click
          "group-active:shadow-[inset_0_-10px_10px_#ffffff3f]",
        )}
      />

      {/* backdrop */}
      <div
        aria-hidden="true"
        className={cn(
          "absolute inset-(--cut) -z-20 [border-radius:var(--radius)] [background:var(--bg)]",
        )}
      />
    </>
  );
}

export const ShimmerButton = React.forwardRef<HTMLButtonElement, ShimmerButtonProps>(
  (
    {
      shimmerColor,
      shimmerSize,
      shimmerDuration,
      borderRadius,
      background,
      className,
      children,
      ...props
    },
    ref,
  ) => (
    <button
      style={shimmerStyle({ shimmerColor, shimmerSize, shimmerDuration, borderRadius, background })}
      className={cn(SHIMMER_CLASSES, className)}
      ref={ref}
      {...props}
    >
      <ShimmerLayers>{children}</ShimmerLayers>
    </button>
  ),
);

ShimmerButton.displayName = "ShimmerButton";

export const ShimmerLink = React.forwardRef<HTMLAnchorElement, ShimmerLinkProps>(
  (
    {
      shimmerColor,
      shimmerSize,
      shimmerDuration,
      borderRadius,
      background,
      className,
      children,
      ...props
    },
    ref,
  ) => (
    <Link
      style={shimmerStyle({ shimmerColor, shimmerSize, shimmerDuration, borderRadius, background })}
      className={cn(SHIMMER_CLASSES, className)}
      ref={ref}
      {...props}
    >
      <ShimmerLayers>{children}</ShimmerLayers>
    </Link>
  ),
);

ShimmerLink.displayName = "ShimmerLink";
