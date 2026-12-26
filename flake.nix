{
  description = "Gufo OCI images for Docker and Podman on AMD RDNA 3.5 APUs (Strix Halo, Strix Point)";

  inputs = {
    gufo-engine.url = "github:gufo-org/gufo";
    # One nixpkgs per image. Resolving the root input independently put a
    # second ROCm, a second clang and a second glibc next to the closure that
    # built the shipped binary, so the development image's cmake, ninja,
    # clang-tools and rocmPackages were not the ones Gufo builds with.
    nixpkgs.follows = "gufo-engine/nixpkgs";
  };

  outputs =
    {
      self,
      nixpkgs,
      gufo-engine,
    }:
    let
      supportedSystems = [ "x86_64-linux" ];
      forAllSystems = nixpkgs.lib.genAttrs supportedSystems;
      # Older engine pins expose ROCm 10.1 as rocm10; newer pins use default.
      # Build both image variants from the same engine/toolchain selection.
      engines = forAllSystems (system:
        let
          upstream = gufo-engine.packages.${system};
          engine = upstream.rocm10 or upstream.default;
        in
        assert nixpkgs.lib.versions.majorMinor engine.toolchain.rocmVersion == "10.1";
        {
          default = engine;
          release = engine.override { releaseVersion = gufo-engine.lib.releaseVersion; };
        });
      pkgs = forAllSystems (system: import nixpkgs {
        inherit system;
        overlays = [ (_final: _prev: {
          rocmPackages = engines.${system}.default.rocmPackages;
        }) ];
      });
      # rocprofiler-sdk for the development image. It has no GPU-target code,
      # but in the engine's package set (gfx1150 and gfx1151) its build
      # dependencies do (RCCL, and with it a second LLVM and Clang), and
      # gufo.cachix.org holds none of that: the image build compiled them for
      # about three hours. Gufo's development shell uses the gfx1151 set's
      # build, which the cache serves. Engine pins without that input keep the
      # engine's own set.
      rocprofilerSdk = forAllSystems (system:
        let
          rocm10 =
            if gufo-engine.inputs ? nixpkgs-rocm10 then
              (import gufo-engine.inputs.nixpkgs-rocm10 { inherit system; }).rocmPackages_10
            else
              { };
        in
        (rocm10.gfx1151 or pkgs.${system}.rocmPackages).rocprofiler-sdk);
      # The Rust toolchain Gufo pins in rust-toolchain.toml, from the engine's
      # own rust-overlay input, so the version follows the engine pin.
      rustToolchain = forAllSystems (system:
        (pkgs.${system}.extend gufo-engine.inputs.rust-overlay.overlays.default)
          .rust-bin.fromRustupToolchainFile "${gufo-engine}/rust-toolchain.toml");
      containerUid = 1000;
      containerGid = 1000;
      containerUser = "${toString containerUid}:${toString containerGid}";
      toolboxesRevision = self.rev or self.dirtyRev or "unknown";
      gufoRevision = gufo-engine.rev or "unknown";
      # Use the source timestamp instead of dockerTools' epoch default, while
      # keeping image metadata reproducible for a given source revision.
      sourceDate = self.lastModifiedDate;
      datePart = offset: length: builtins.substring offset length sourceDate;
      imageCreated = "${datePart 0 4}-${datePart 4 2}-${datePart 6 2}T${datePart 8 2}:${datePart 10 2}:${datePart 12 2}Z";
      imageMetadata = version: {
        imageTag = version;
        imageLabels = {
          "org.opencontainers.image.created" = imageCreated;
          "org.opencontainers.image.version" = version;
          "org.opencontainers.image.revision" = toolboxesRevision;
          "org.opencontainers.image.source" = "https://github.com/gufo-org/toolboxes";
          "org.gufo.engine.revision" = gufoRevision;
        };
      };
      edgeImage = imageMetadata "edge";
      releaseImage = imageMetadata gufo-engine.lib.releaseVersion;

      commonRuntimePkgs =
        system:
        let
          p = pkgs.${system};
        in
        [
          p.bashInteractive
          p.coreutils
          p.findutils
          p.gnugrep
          p.gnused
          p.gawk
          p.procps
          p.glibcLocales
          p.cacert
          p.which
          p.curl
          p.jq
          p.less
          p.ncurses
        ];

      # The GPU targets the engine carries code for. Engines before
      # gfx1150 support build gfx1151 alone and do not report it.
      gpuTargets = system: engines.${system}.default.gpuTargets or [ "gfx1151" ];

      # Minimal conventional filesystem around the immutable Nix closures.
      ociFilesystemCommands = system: ''
        mkdir -p bin usr/bin usr/lib tmp etc var/tmp var/log home/gufo nix/store
        # Gufo's default extension store. Docker seeds a new named volume
        # mounted here with this directory's owner; without it the volume is
        # owned by root and `gufo extension install` cannot take its lock.
        mkdir -p home/gufo/.local/share/gufo/extensions
        chmod 1777 tmp var/tmp

        ln -sf /bin/bash bin/sh
        ln -sf /bin/bash usr/bin/sh
        ln -sf /bin/env usr/bin/env

        if [ -f bin/gufo ]; then
          ln -sf gufo bin/strix
        fi

        cat > etc/passwd << 'EOF'
        root:x:0:0:root:/root:/bin/bash
        gufo:x:${toString containerUid}:${toString containerGid}:Gufo:/home/gufo:/bin/bash
        nobody:x:65534:65534:Nobody:/:/bin/false
        EOF

        cat > etc/group << 'EOF'
        root:x:0:
        gufo:x:${toString containerGid}:
        video:x:44:gufo
        render:x:107:gufo
        nogroup:x:65534:
        EOF

        cat > etc/os-release << 'EOF'
        NAME="Gufo OCI Image"
        ID=gufo
        VERSION_ID="1.0"
        PRETTY_NAME="Gufo Docker/Podman Image (${nixpkgs.lib.concatStringsSep ", " (gpuTargets system)} + XDNA2)"
        HOME_URL="https://github.com/gufo-org/toolboxes"
        SUPPORT_URL="https://github.com/gufo-org/toolboxes/issues"
        BUG_REPORT_URL="https://github.com/gufo-org/toolboxes/issues"
        EOF
        ln -sf ../etc/os-release usr/lib/os-release
      '';

      # dockerTools applies these to archive metadata under fakeroot. They are
      # never executed by a running container and grant no runtime privilege.
      commonArchiveOwnershipCommands = ''
        chown -R ${toString containerUid}:${toString containerGid} home/gufo
      '';

      commonEnv = system: [
        "PATH=/bin:/usr/bin:/usr/local/bin"
        "LANG=en_US.UTF-8"
        "LC_ALL=en_US.UTF-8"
        # glibcLocales carries the archive; without this pointer the images
        # ship a locale they cannot load and every shell warns about it.
        "LOCALE_ARCHIVE=${pkgs.${system}.glibcLocales}/lib/locale/locale-archive"
        # nixpkgs' curl and git (and so `gufo extension install` from a Git
        # or registry source) only find the cacert bundle through this; without
        # it every HTTPS fetch fails with "unable to get local issuer
        # certificate".
        "SSL_CERT_FILE=${pkgs.${system}.cacert}/etc/ssl/certs/ca-bundle.crt"
        "HOME=/home/gufo"
        "USER=gufo"
        "NIX_REMOTE=local"
        "NIX_PAGER=cat"
      ];

      gpuEnv =
        system:
        commonEnv system
        ++ [
          "ROCM_PATH=${pkgs.${system}.rocmPackages.clr}"
          "HIP_PLATFORM=amd"
        ];

      imageModules = forAllSystems (
        system:
        let
          p = pkgs.${system};
          shared = {
            inherit
              p
              containerUser
              imageCreated
              ;
            ociFilesystemCommands = ociFilesystemCommands system;
            commonRuntimePkgs = commonRuntimePkgs system;
          };
          modules = variant: image: engine: [
            (import ./nix/gufo-runtime.nix (
              shared
              // image
              // {
                inherit engine commonArchiveOwnershipCommands variant;
                gpuEnv = gpuEnv system;
              }
            ))
            (import ./nix/gufo-dev.nix (
              shared
              // image
              // {
                inherit engine commonArchiveOwnershipCommands variant;
                gpuEnv = gpuEnv system;
                rocprofilerSdk = rocprofilerSdk.${system};
                rustToolchain = rustToolchain.${system};
              }
            ))
          ];
        in
        modules null edgeImage engines.${system}.default
        ++ modules "release" releaseImage engines.${system}.release
      );
    in
    {
      packages = forAllSystems (
        system:
        nixpkgs.lib.mergeAttrsList (map (module: module.packages) imageModules.${system})
        // {
          default = self.packages.${system}.gufo-runtime-image;
          # The engine inside gufo-runtime-release-image, for the portable
          # Linux release archive (linux/build-tarball).
          gufo-release = engines.${system}.release;
        }
      );

      apps = forAllSystems (
        system: nixpkgs.lib.mergeAttrsList (map (module: module.apps) imageModules.${system})
      );
    };
}
