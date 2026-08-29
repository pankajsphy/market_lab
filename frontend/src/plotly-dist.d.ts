// `@types/plotly.js` only declares types for the bare "plotly.js"
// specifier -- this subpath (the pre-built browser bundle, see
// useScrollRefresh.ts for why it's used instead) has no declaration of
// its own. It's genuinely the same library/API surface, just a different
// packaged file, so reusing the main types here is accurate.
declare module "plotly.js/dist/plotly" {
  import Plotly from "plotly.js";
  export default Plotly;
}
