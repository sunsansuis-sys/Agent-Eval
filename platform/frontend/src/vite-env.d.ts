/// <reference types="vite/client" />
declare module '*wave.js' {
  export function drawField(canvas: HTMLCanvasElement): () => void
}
