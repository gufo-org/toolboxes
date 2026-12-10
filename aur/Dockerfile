# Clean Arch Linux, as in a clean-chroot build: base-devel plus ccache only.
# Arch is a rolling release, so this follows the current repositories on
# purpose: the check sees what an AUR user building today would see. makepkg
# installs the recipe's own dependencies, and build-aur installs namcap only
# around the build, so a missing makedepend fails here.
FROM archlinux:base-devel
RUN pacman -Syu --noconfirm --needed ccache \
    && pacman -Scc --noconfirm \
    && useradd --create-home builder \
    && printf 'builder ALL=(root) NOPASSWD: /usr/bin/pacman\n' > /etc/sudoers.d/builder \
    && chmod 0440 /etc/sudoers.d/builder
