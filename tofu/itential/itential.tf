# One Docker host for the itential-dev-stack (Platform, MongoDB, Redis, Gateway 5, Gateway 4,
# MCP), single-homed on vmbr1 (ADR 0030, ADR 0035). Cloned from the Ubuntu template; guest
# configuration is ansible/playbooks/itential.yml.
#
# ADR 0063: the VM returns as `itential-dev`, the dev stack for Copilot prototyping. The resource
# address stays `proxmox_virtual_environment_vm.itential` so the state left empty by the S11.8
# destroy still matches; only the name, tags and description change.

resource "proxmox_virtual_environment_vm" "itential" {
  node_name   = var.node_name
  vm_id       = var.vm.vm_id
  name        = var.vm.name
  description = "Itential dev stack for Copilot prototyping: Platform, Gateway 5 and MCP as containers (PID S4, ADR 0035, ADR 0063)"
  tags        = ["phase-5", "itential-dev"]
  # Retired (ADR 0088, 2026-11-30): the owner stopped the VM and set onboot=0; it is not deleted. Declared the same
  # way here, so a plan shows no drift and an apply cannot start it again.
  on_boot = false
  started = false

  clone {
    vm_id = var.template_vm_id
    full  = true
  }

  machine       = "q35"
  scsi_hardware = "virtio-scsi-single"

  # The Ubuntu template carries no qemu-guest-agent (itential-host.yml installs it), so the provider would wait
  # its full default of 15 minutes on a first apply and on every refresh until then (measured 15m21s for clab
  # on 2026-09-16). Two minutes, as tofu/platform-ha2 (lab-build-lessons, 2026-09-06).
  agent {
    enabled = true
    timeout = "2m"
  }

  cpu {
    type  = "host"
    cores = var.vm.cores
  }

  memory {
    dedicated = var.vm.memory_mb
  }

  operating_system {
    type = "l26"
  }

  disk {
    datastore_id = "local-lvm"
    interface    = "scsi0"
    size         = var.vm.disk_gb
    discard      = "on"
    iothread     = true
  }

  network_device {
    bridge = "vmbr1"
    model  = "virtio"
  }

  serial_device {}

  vga {
    type = "serial0"
  }

  initialization {
    datastore_id = "local-lvm"
    interface    = "ide2"

    dns {
      domain  = "lab.internal"
      servers = var.dns_servers
    }

    ip_config {
      ipv4 {
        address = var.vm.ip
        gateway = var.gateway
      }
    }

    user_account {
      username = "ubuntu"
      keys     = [var.ssh_public_key]
    }
  }
}

output "itential" {
  value = { vm_id = proxmox_virtual_environment_vm.itential.vm_id, ip = var.vm.ip }
}
