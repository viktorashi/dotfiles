return {
  -- Use ty for type checking
  {
    -- Use local fork with the viperserver config
    "neovim/nvim-lspconfig",
    dir = "/Users/viktorashi/nerdin/nvim-lspconfig",
    opts = {
      servers = {
        pyrefly = {
          root_dir = function(fname)
            local util = require("lspconfig.util")
            -- Do not start pyrefly if ty.toml is present
            if util.root_pattern("ty.toml")(fname) then
              return nil
            end
            return util.root_pattern(
              "pyproject.toml",
              "setup.py",
              "setup.cfg",
              "requirements.txt",
              ".git"
            )(fname)
          end,
        },
        ty = {
          root_dir = function(fname)
            local util = require("lspconfig.util")
            return util.root_pattern("ty.toml")(fname)
          end,
        },
        ruff_lsp = {},
        pyright = { enabled = false },
        basedpyright = { enabled = false },
        gopls = {
          settings = {
            gopls = {
              buildFlags = { "-tags=e2e" },
            },
          },
        },
        viperserver = {
          -- mason = false tells LazyVim not to try installing this via mason
          mason = false,
          viperserver_jar_path = vim.fn.expand(
            "~/Documents/faculta/an2/analiza-programelor-pentru-securitatea-software/ViperToolsMacARM/backends/viperserver.jar"
          ),
          z3_path = vim.fn.expand(
            "~/Documents/faculta/an2/analiza-programelor-pentru-securitatea-software/ViperToolsMacARM/z3/bin/z3"
          ),
          boogie_path = vim.fn.expand(
            "~/Documents/faculta/an2/analiza-programelor-pentru-securitatea-software/ViperToolsMacARM/boogie/Binaries/Boogie"
          ),
        },
      },
    },
    -- Register .vpr / .sil as the 'viper' filetype
    init = function()
      vim.filetype.add({ extension = { vpr = "viper", sil = "viper" } })
    end,
  },

  -- Set Ruff as the default formatter
  {
    "stevearc/conform.nvim",
    opts = {
      formatters_by_ft = {
        python = { "ruff_format" },
      },
    },
  },
}
