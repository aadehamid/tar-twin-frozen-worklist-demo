/// <reference types="vite/client" />

declare module "plotly.js-basic-dist-min" {
  const Plotly: {
    react(
      root: HTMLElement,
      data: Array<Record<string, unknown>>,
      layout?: Record<string, unknown>,
      config?: Record<string, unknown>,
    ): Promise<void>;
    purge(root: HTMLElement): void;
    Plots: {
      resize(root: HTMLElement): void;
    };
  };
  export default Plotly;
}
