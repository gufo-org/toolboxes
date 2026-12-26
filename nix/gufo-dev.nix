{
  p,
  engine,
  rocprofilerSdk,
  rustToolchain,
  commonRuntimePkgs,
  ociFilesystemCommands,
  commonArchiveOwnershipCommands,
  containerUser,
  gpuEnv,
  imageTag,
  imageCreated,
  imageLabels,
  variant ? null,
}:
let
  packageSuffix = if variant == null then "" else "-${variant}";
  # XRT with its amdxdna plugin, as the engine links it. Engine pins before
  # the NPU runtime have none.
  xrt = engine.xrt or null;
  # mlir-aie (IRON) and Peano, for compiling NPU designs; absent before Gufo
  # passed them through.
  iron = engine.iron or null;

  # ccache enters the image as its plain binary only. The package also ships
  # cc, c++, gcc and g++ masquerade symlinks, which would collide with the
  # compiler wrapper once dockerTools flattens the image contents.
  ccacheBin = p.runCommand "gufo-dev-ccache-bin" { } ''
    mkdir -p $out/bin
    ln -s ${p.ccache}/bin/ccache $out/bin/ccache
  '';

  # Gufo's CMake build discovers everything below through find_package,
  # find_path or find_program: a host C and C++ compiler with pkg-config, the
  # compiler cache, and the development outputs of every library it links
  # against. libuuid is XRT's header dependency. The runtime image ships shared
  # objects only, so this set stays in the development image.
  hostBuildPackages = [
    p.stdenv.cc
    p.pkg-config
    ccacheBin
    p.icu
    p.ffmpeg-headless
    p.libopus
    p.libuuid
    p.openssl
    p.libwebp
  ];

  rocmBuildPackages = [
    p.rocmPackages.clr
    p.rocmPackages.hipblas
    p.rocmPackages.hipblas-common
    p.rocmPackages.hipblaslt
    p.rocmPackages.rocblas
    p.rocmPackages.hipcub
    p.rocmPackages.rocprim
    p.rocmPackages.rocwmma
    p.rocmPackages.rocprofiler-register
    rocprofilerSdk
  ];

  # Development tools that belong on PATH but not in the dependency search
  # paths: GNU make for generators other than Ninja, ffmpeg and ffprobe because
  # a source build keeps the bare command names, the glibc locale command that
  # one CLI test runs, and a Python with the packages the CPU tests import:
  # numpy for the reference comparisons, jsonschema for the extension schema,
  # and the OpenAI client, which brings httpx, for the functional harness.
  devTools = [
    p.gnumake
    p.ffmpeg-headless
    (p.lib.getBin p.stdenv.cc.libc)
    (p.python3.withPackages (ps: [
      ps.jsonschema
      ps.numpy
      ps.openai
    ]))
  ];

  # Transitive CMake configuration providers: hip-config-amd.cmake searches for
  # AMDDeviceLibs, amd_comgr and hsa-runtime64, the HSA runtime configuration
  # searches for LibElf, and the rocprofiler-sdk configuration searches for
  # libdw. All of them are already in the image closure as dependencies; this
  # list only puts their cmake directories on the search path.
  rocmTransitives = [
    p.rocmPackages.rocm-device-libs
    p.rocmPackages.rocm-comgr
    p.rocmPackages.rocm-runtime
    p.elfutils
  ];

  buildPackages = hostBuildPackages ++ rocmBuildPackages ++ rocmTransitives;

  # A Nix image has no /opt/rocm and no system /usr/include, so every output
  # that carries headers or libraries has to be in the closure and named in
  # CMAKE_PREFIX_PATH: CMake's find_package, find_path and find_library use
  # that prefix as their search channel.
  buildOutputs =
    (map p.lib.getDev buildPackages) ++ (map p.lib.getLib buildPackages);

  cmakePrefixPath = p.lib.concatMapStringsSep ":" (
    pkg: "${p.lib.getDev pkg}:${p.lib.getLib pkg}"
  ) buildPackages;

  # pkg_check_modules reads only PKG_CONFIG_PATH, because the pkg-config
  # wrapper's built-in search directory belongs to its own store path. Gufo
  # queries libwebp directly, the Rust bundle's CMake file queries opus, and the
  # embedding_gemma2 extension queries the FFmpeg libraries.
  pkgConfigPackages = [
    p.libwebp
    p.libopus
    p.ffmpeg-headless
    p.icu
    p.openssl
  ];

  pkgConfigPath = p.lib.concatMapStringsSep ":" (
    pkg: "${p.lib.getDev pkg}/lib/pkgconfig:${pkg}/share/pkgconfig"
  ) pkgConfigPackages;

  imageArgs = {
    name = "ghcr.io/gufo-org/toolboxes/gufo-dev";
    tag = imageTag;
    created = imageCreated;
    contents = [
      engine
      p.radeontop
      p.git
      p.jujutsu
      p.ripgrep
      p.cmake
      p.ninja
      p.gdb
      p.clang-tools
      rustToolchain
    ]
    ++ p.lib.optionals (xrt != null) [
      xrt
      p.libuuid
    ]
    ++ p.lib.optional (iron != null) iron
    ++ devTools
    ++ buildOutputs
    ++ commonRuntimePkgs;
    extraCommands = ociFilesystemCommands;
    fakeRootCommands = commonArchiveOwnershipCommands;
    config = {
      Labels = imageLabels;
      Env = gpuEnv ++ [
        # nixpkgs ships the device-library path in clr's setup-hook, which only
        # runs inside nix builds; hipcc in the image needs it from the env.
        "HIP_DEVICE_LIB_PATH=${p.rocmPackages.rocm-device-libs}/amdgcn/bitcode"
        # The compiler wrapper reads its crt and link flags from this path in
        # place of the stdenv setup hook, which never runs in a running image.
        "NIX_CC=${p.stdenv.cc}"
        # Replaces the former GUFO_HIPCUB_ROOT, GUFO_ROCPRIM_ROOT and
        # GUFO_ROCWMMA_ROOT entries, which no build in either repository read.
        "CMAKE_PREFIX_PATH=${cmakePrefixPath}"
        "PKG_CONFIG_PATH=${pkgConfigPath}"
        # Cargo links its test and tool binaries with -lopus and no -L path.
        # The compiler wrapper takes that path from a setup hook that never
        # runs in a running image, so name the directory here.
        "LIBRARY_PATH=${p.lib.getLib p.libopus}/lib"
        # Compiler-cache policy mirrors Gufo's development shell: CMake
        # attaches ccache as the C/C++ launcher whenever it is on PATH.
        # CCACHE_DIR stays at the user default so a container run can mount
        # it as a volume; CCACHE_BASEDIR stays unset because the checkout
        # path varies per run.
        "CCACHE_COMPILERCHECK=content"
        "CCACHE_MAXSIZE=2G"
        "CCACHE_NOHASHDIR=true"
      ]
      # CMake finds XRT here when building Gufo.
      ++ p.lib.optional (xrt != null) "XILINX_XRT=${xrt}/opt/xilinx/xrt"
      # CMake compiles Gufo's NPU designs with this Python (cmake/GufoNpuDesigns.cmake).
      ++ p.lib.optionals (iron != null) [
        "GUFO_IRON_PYTHON=${iron}/bin/python3"
        "PEANO_INSTALL_DIR=${iron.peano}"
      ];
      Cmd = [ "/bin/bash" ];
      User = containerUser;
      WorkingDir = "/home/gufo";
    };
  };

  image = p.dockerTools.buildLayeredImage imageArgs;
  stream = p.dockerTools.streamLayeredImage imageArgs;
in
{
  packages = {
    "gufo-dev${packageSuffix}-image" = image;
    "stream-gufo-dev${packageSuffix}" = stream;
  };

  apps."stream-gufo-dev${packageSuffix}" = {
    type = "app";
    program = "${stream}";
  };
}
