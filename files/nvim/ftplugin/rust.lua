-- Experimental host-cfg fix for this ESP project only.
-- Source: github.com/viktorashi/rust-analyzer, branch fix-build-script-host-cfg.
-- Revert: remove this file; rustaceanvim then uses the project's original cmd.
local root = vim.fs.root(0, "Cargo.toml")
if
  not root
  or vim.fn.fnamemodify(root, ":t")
    ~= "doamna-scufileasa-proiect-esp32"
then
  return
end

local config = vim.lsp.config["rust-analyzer"]
local cargo = config
  and vim.tbl_get(
    config,
    "settings",
    "rust-analyzer",
    "cargo"
  )
if
  not cargo
  or cargo.target ~= "xtensa-esp32-none-elf"
  or vim.tbl_get(
      cargo,
      "extraEnv",
      "RUSTUP_TOOLCHAIN"
    )
    ~= "esp"
then
  return
end

local patched = vim.fn.expand(
  "~/.local/share/rust-analyzer-host-cfg/bin/rust-analyzer"
)
if vim.fn.executable(patched) == 1 then
  vim.lsp.config(
    "rust-analyzer",
    { cmd = { patched } }
  )
end
