// Hub virtual network created for a private ContentFlow deployment (when no Azure Landing Zone hub is reused).
// Optional: Azure Bastion and a Windows jumpbox for operators to reach the internal web app and APIs.

@description('Hub virtual network name')
param hubVnetName string

@description('Location for the hub resources')
param location string = resourceGroup().location

@description('Address space of the hub virtual network')
param addressPrefix string

@description('Deploy Azure Bastion (Basic)')
param deployBastion bool = true

@description('Address prefix of AzureBastionSubnet (/26 or larger)')
param bastionSubnetPrefix string

@description('Deploy a Windows jumpbox virtual machine')
param deployJumpbox bool = true

@description('Address prefix of the jumpbox subnet')
param jumpboxSubnetPrefix string

@description('Jumpbox virtual machine name')
param jumpboxVmName string

@description('Jumpbox virtual machine size')
param jumpboxVmSize string = 'Standard_D2s_v4'

@description('Jumpbox local administrator user name')
param jumpboxAdminUsername string = 'contentflowadmin'

@description('Jumpbox local administrator password')
@secure()
param jumpboxAdminPassword string = ''

@description('Name prefix for hub resources')
param namePrefix string

@description('Tags for resources')
param tags object = {}

var jumpboxSubnetName = 'snet-jumpbox'

resource jumpboxNsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = if (deployJumpbox) {
  name: 'nsg-${hubVnetName}-${jumpboxSubnetName}'
  location: location
  tags: tags
  properties: {
    securityRules: deployBastion ? [
      {
        name: 'allow-rdp-from-bastion'
        properties: {
          priority: 100
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: bastionSubnetPrefix
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '3389'
        }
      }
    ] : []
  }
}

// Outbound internet for the jumpbox (Entra sign-in, browser, updates) without a public IP on the VM
resource natPublicIp 'Microsoft.Network/publicIPAddresses@2024-05-01' = if (deployJumpbox) {
  name: 'pip-nat-${namePrefix}'
  location: location
  tags: tags
  sku: {
    name: 'Standard'
  }
  properties: {
    publicIPAllocationMethod: 'Static'
  }
}

resource natGateway 'Microsoft.Network/natGateways@2024-05-01' = if (deployJumpbox) {
  name: 'nat-${namePrefix}'
  location: location
  tags: tags
  sku: {
    name: 'Standard'
  }
  properties: {
    idleTimeoutInMinutes: 4
    publicIpAddresses: [
      {
        id: natPublicIp.id
      }
    ]
  }
}

var bastionSubnet = {
  name: 'AzureBastionSubnet'
  properties: {
    addressPrefix: bastionSubnetPrefix
  }
}

var jumpboxSubnet = {
  name: jumpboxSubnetName
  properties: {
    addressPrefix: jumpboxSubnetPrefix
    networkSecurityGroup: {
      id: jumpboxNsg.id
    }
    natGateway: {
      id: natGateway.id
    }
    defaultOutboundAccess: false
  }
}

resource hubVnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: hubVnetName
  location: location
  tags: tags
  properties: {
    addressSpace: {
      addressPrefixes: [addressPrefix]
    }
    subnets: concat(deployBastion ? [bastionSubnet] : [], deployJumpbox ? [jumpboxSubnet] : [])
  }
}

resource bastionPublicIp 'Microsoft.Network/publicIPAddresses@2024-05-01' = if (deployBastion) {
  name: 'pip-bas-${namePrefix}'
  location: location
  tags: tags
  sku: {
    name: 'Standard'
  }
  properties: {
    publicIPAllocationMethod: 'Static'
  }
}

resource bastion 'Microsoft.Network/bastionHosts@2024-05-01' = if (deployBastion) {
  name: 'bas-${namePrefix}'
  location: location
  tags: tags
  sku: {
    name: 'Basic'
  }
  properties: {
    ipConfigurations: [
      {
        name: 'ipconfig'
        properties: {
          subnet: {
            id: '${hubVnet.id}/subnets/AzureBastionSubnet'
          }
          publicIPAddress: {
            id: bastionPublicIp.id
          }
        }
      }
    ]
  }
}

resource jumpboxNic 'Microsoft.Network/networkInterfaces@2024-05-01' = if (deployJumpbox) {
  name: 'nic-${jumpboxVmName}'
  location: location
  tags: tags
  properties: {
    ipConfigurations: [
      {
        name: 'ipconfig'
        properties: {
          privateIPAllocationMethod: 'Dynamic'
          subnet: {
            id: '${hubVnet.id}/subnets/${jumpboxSubnetName}'
          }
        }
      }
    ]
  }
}

resource jumpbox 'Microsoft.Compute/virtualMachines@2024-07-01' = if (deployJumpbox) {
  name: jumpboxVmName
  location: location
  tags: tags
  properties: {
    hardwareProfile: {
      vmSize: jumpboxVmSize
    }
    osProfile: {
      computerName: take(jumpboxVmName, 15)
      adminUsername: jumpboxAdminUsername
      adminPassword: jumpboxAdminPassword
      windowsConfiguration: {
        enableAutomaticUpdates: true
        provisionVMAgent: true
        patchSettings: {
          patchMode: 'AutomaticByOS'
        }
      }
    }
    storageProfile: {
      imageReference: {
        publisher: 'MicrosoftWindowsServer'
        offer: 'WindowsServer'
        sku: '2025-datacenter-g2'
        version: 'latest'
      }
      osDisk: {
        createOption: 'FromImage'
        deleteOption: 'Delete'
        managedDisk: {
          storageAccountType: 'StandardSSD_LRS'
        }
      }
    }
    networkProfile: {
      networkInterfaces: [
        {
          id: jumpboxNic.id
          properties: {
            deleteOption: 'Delete'
          }
        }
      ]
    }
    securityProfile: {
      securityType: 'TrustedLaunch'
      uefiSettings: {
        secureBootEnabled: true
        vTpmEnabled: true
      }
    }
    diagnosticsProfile: {
      bootDiagnostics: {
        enabled: true
      }
    }
  }
}

output hubVnetId string = hubVnet.id
output hubVnetName string = hubVnet.name
output bastionName string = deployBastion ? bastion.name : ''
output jumpboxVmName string = deployJumpbox ? jumpbox.name : ''
