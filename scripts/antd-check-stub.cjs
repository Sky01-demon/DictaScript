// Minimal antd stub for headless logic checks (mirrors electron-stub.cjs purpose).
module.exports = {
  message: { error() {}, success() {}, info() {}, warning() {} },
  theme: {
    useToken: () => ({ token: {} }),
    getDesignToken: () => ({}),
    defaultAlgorithm: null,
    darkAlgorithm: null,
    compactAlgorithm: null,
  },
};
