/** Which of the 256 experts Penteli keeps in each of its 40 blocks: one bit per expert, 32 bytes per block, lowest bit first. */
export const BLOCKS = 40;
export const EXPERTS = 256;
export const KEPT_PER_BLOCK = 160;
const PACKED =
  "vjniZHdzv63sXnrf6eJ8G97Vs/CibF+v/W3UzsdGr3eb42h7LeF7ah6g3M79trXu9jT/ni/rSU7rdv/6P8PnoSuodd799e8P3vluYUzLP+q9add+LVkuYvrbCfd7+HdaXz/+y3reSzjwU4Wnj//K4c" +
  "0u7/sdKtvKnzPDSfyt7t93zVsnXG+YR3Z7Jz5/uUHW0ybh3fsr9f3vOeL14zr+7H9bG15v6Lp7+NPbF+Qt4/dtsWLfc+V+234dkmSOe3e5d06/X4/uh+rFGQI/X9Xv7574tjY/4Nav941z61bmDPpz" +
  "t/l/k35t+bI1mGN6nLTc/Cl7/3O7r31OCn81vlKOPyh+xkljPbf201vTov374+AKL9cx+98d//883n3notcxOu+7esSmd5y/K/ern/TXVPJg25X9XXL5rE5vX0etndbwEoyD/faK/vfun69LLEX33T" +
  "t31+/qzvV3naU/J1dJSz/+0Tnvfd1M1F41C26L0O1Vfb32NWXku6w/33teyv5T+Z9pGHfVO/598b7rLU7+m7vL5vM3Evu6movuhfXEMa+wvH/3qzLftoRznvI39e0Z3fPpO3XZrG8mtbE2/t/zZI/V" +
  "pFf77yHk1fdfd9fx/+lB5smV9iZX63fd+2xG9XEZ7bZ3v3Mij1Op/jPX6O2c/ulbazP+p+5kwgO7fI/27K/xy799un32bBmbTZ3m12V3f+vL9v8jbtB8l9Rn8yIZ1Vzp7Fb+3tYvm+H+fYz/2vtNya" +
  "K+/dyxiz3ncP+WFBXbbzteB5f7/l0bvQfR3uicWZx6t/sjlv3h/+9ysMfLturMLw339bf65zvy+U2ZzMva79c1Pl/6pn8vPz8rsgYSnrP8TO8rVCtVkWj3tKp/1u38/776yuDZj7Wn+Oez+90LF0/3" +
  "/q0p2121nnvRl/ve/R70PlIz456/be3Xpbi4cDFzun2y5phkP79nX3vef5+9yV3uuBX95hTg2nT5/Pk5U+fR3v7ldwj2+8fmyNIxdzej92tNGE3/E+K9/y3+ln+ckf9+Pv4//5JrsvLweFf0Ml/Te2" +
  "wkrtz7+lmrcv4s/FbKZfvxuV/6Gzt9uI3hHZdbIt9zkv3R6T/veo+36f1cK1nSt2w93XTXaz9du3T4sefH29ctfU/fcOyrpMfy9zw87z6H7HOJEy7Y7/dk7ty/enn4qvXT6/7b2eBHm9za6yrDms1Z" +
  "vcWnT99L6vPf/LvteGN2P/0q7sMhy9+24resad9ta/utWmYu64j9zqlu+tdZfVw3lD9Dz9eenp9ZT6r6e4q/L9ua9zZS97O9H/NsdPdc+pUetyrfVPcyv6FnI/xNivhiz/vTuNL7tv0yaY0w7N/o9K" +
  "YvZ297ndn5N/N/XxtfeeRz5tHewilb36r7p9fuTn1128+VPfuN2AfLffNpxp3n/ZfcXH1nfz9K4wvR75srX3axtf5oTeX+vytMXsbad9X6yk+TumUf5ytTyjf4Zsv+J1fNy/nfu+2zVn8G6vF/+9Im" +
  "7akNxDPb9scrnv6/F11n2yr6zsdc+abWt1/h+/22zb5R/IQhy7//bsbz/gtf8b9h9RuXrkhfb75apZFvfuGyTsslz63m+dv1C6LRtiVezuP+clv/76iv2cL8/n8Izeb4rPdqvQVyn8R/jszUJo79lx" +
  "1Xv/d/87azt53nLv1ZJe6tiHt+r3+v2B9Xn99M/C7eFIbX8//3jQvgxXc=";

let bits: string | undefined;
export const isKept = (block: number, expert: number) => (((bits ??= atob(PACKED)).charCodeAt(block * 32 + (expert >> 3)) >> (expert & 7)) & 1) === 1;
