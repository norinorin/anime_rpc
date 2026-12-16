{
  description = "Anime RPC - Discord Rich Presence integration";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
    pyproject-nix = {
      url = "github:pyproject-nix/pyproject.nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    uv2nix = {
      url = "github:pyproject-nix/uv2nix";
      inputs.pyproject-nix.follows = "pyproject-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    pyproject-build-systems = {
      url = "github:pyproject-nix/build-system-pkgs";
      inputs.pyproject-nix.follows = "pyproject-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs = {
    self,
    nixpkgs,
    uv2nix,
    pyproject-nix,
    pyproject-build-systems,
  }: let
    systems = ["x86_64-linux" "aarch64-linux" "x86_64-darwin" "aarch64-darwin"];
    forAllSystems = nixpkgs.lib.genAttrs systems;
    workspace = uv2nix.lib.workspace.loadWorkspace {workspaceRoot = ./.;};
  in {
    packages = forAllSystems (system: let
      pkgs = nixpkgs.legacyPackages.${system};
      inherit (pkgs) lib;

      date = self.lastModifiedDate or "20261006000000";
      y = lib.substring 0 4 date; # "2026"
      m = toString (lib.toIntBase10 (lib.substring 4 2 date));
      d = toString (lib.toIntBase10 (lib.substring 6 2 date));
      dev =
        if self ? revCount
        then toString self.revCount
        else "0";
      gitHash =
        if self ? shortRev
        then "+g${self.shortRev}"
        else "+dirty";

      version = "${y}.${m}.${d}.0.dev${dev}${gitHash}";
      pythonSet = pkgs.callPackage ./nix/package.nix {
        inherit workspace pyproject-nix pyproject-build-systems version;
      };
      venv = pythonSet.mkVirtualEnv "anime-rpc-env" workspace.deps.default;
      runtimeDeps = lib.optionals pkgs.stdenv.hostPlatform.isLinux [pkgs.zenity];
    in {
      default = pkgs.writeShellScriptBin "anime_rpc" ''
        ${lib.optionalString (runtimeDeps != []) ''
          export PATH="${lib.makeBinPath runtimeDeps}:$PATH"
        ''}
        exec ${venv}/bin/anime_rpc "$@"
      '';
    });

    overlays.default = final: prev: {
      mpvScripts =
        prev.mpvScripts
        // {
          simple-mpv-webui = prev.mpvScripts.simple-mpv-webui.overrideAttrs (old: {
            postPatch =
              (old.postPatch or "")
              + ''
                substituteInPlace main.lua \
                  --replace 'local values = {' \
                            'local values = { ["working-dir"] = mp.get_property("working-directory") or "",'
              '';
          });
        };
    };

    homeModules = {
      default = self.homeModules.anime_rpc;
      anime_rpc = {...}: {
        imports = [./nix/hm-module.nix];
        _module.args = {inherit self;};
      };
    };

    devShells = forAllSystems (system: let
      pkgs = nixpkgs.legacyPackages.${system};
      python = pkgs.python3;
    in {
      default = pkgs.mkShell {
        packages =
          [
            python
            pkgs.python3Packages.pytest
            pkgs.ruff
            pkgs.basedpyright
            pkgs.uv
            pkgs.tailwindcss_4
          ]
          ++ pkgs.lib.optionals pkgs.stdenv.hostPlatform.isLinux [
            pkgs.zenity
          ];

        env =
          {
            UV_PYTHON = "${python}/bin/python3";
            UV_PYTHON_PREFERENCE = "only-system";
            # use nix provided ruff and basedpyright
            UV_NO_GROUP = "lint";
          }
          // pkgs.lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
            LD_LIBRARY_PATH = pkgs.lib.makeLibraryPath [
              pkgs.stdenv.cc.cc.lib
              pkgs.libmediainfo
              pkgs.alsa-lib
              pkgs.libpulseaudio
              pkgs.libX11
            ];
          };

        shellHook = ''
          if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
            git config core.hooksPath .githooks
          fi

          if [ -L .venv/bin/python ] && [ "$(readlink -f .venv/bin/python)" != "$(readlink -f "${python}/bin/python3")" ]; then
            echo "Stale .venv detected (nixpkgs Python changed); recreating..."
            rm -rf .venv
            uv sync --frozen
          fi
        '';
      };

      screenshots = pkgs.mkShell {
        packages = [
          (python.withPackages (ps: [ps.playwright]))
          pkgs.playwright-driver.browsers
          pkgs.imagemagick
        ];

        env = {
          PLAYWRIGHT_BROWSERS_PATH = "${pkgs.playwright-driver.browsers}";
          PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD = "1";
        };
      };
    });
  };
}
