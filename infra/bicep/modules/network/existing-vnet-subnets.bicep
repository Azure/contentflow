// Creates the ContentFlow subnets in an existing (customer-provided) virtual network.
// Deployed at the scope of the virtual network's resource group.

@description('Name of the existing virtual network')
param vnetName string

@description('Location of the existing virtual network')
param location string

@description('Name of the Container Apps environment infrastructure subnet')
param containerAppsSubnetName string

@description('Address prefix of the Container Apps subnet')
param containerAppsSubnetPrefix string

@description('Name of the private endpoint subnet')
param privateEndpointSubnetName string

@description('Address prefix of the private endpoint subnet')
param privateEndpointSubnetPrefix string

@description('Next-hop IP address (hub firewall) for egress from the Container Apps subnet. Empty uses the platform-managed egress.')
param egressNextHopIp string = ''

@description('Tags for resources')
param tags object = {}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' existing = {
  name: vnetName
}

resource containerAppsNsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: 'nsg-${vnetName}-${containerAppsSubnetName}'
  location: location
  tags: tags
  properties: {
    securityRules: []
  }
}

resource privateEndpointNsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: 'nsg-${vnetName}-${privateEndpointSubnetName}'
  location: location
  tags: tags
  properties: {
    securityRules: []
  }
}

resource egressRouteTable 'Microsoft.Network/routeTables@2024-05-01' = if (!empty(egressNextHopIp)) {
  name: 'rt-${vnetName}-${containerAppsSubnetName}'
  location: location
  tags: tags
  properties: {
    disableBgpRoutePropagation: false
    routes: [
      {
        name: 'default-via-hub-firewall'
        properties: {
          addressPrefix: '0.0.0.0/0'
          nextHopType: 'VirtualAppliance'
          nextHopIpAddress: egressNextHopIp
        }
      }
    ]
  }
}

resource containerAppsSubnet 'Microsoft.Network/virtualNetworks/subnets@2024-05-01' = {
  parent: vnet
  name: containerAppsSubnetName
  properties: {
    addressPrefix: containerAppsSubnetPrefix
    networkSecurityGroup: {
      id: containerAppsNsg.id
    }
    routeTable: empty(egressNextHopIp) ? null : {
      id: egressRouteTable.id
    }
    delegations: [
      {
        name: 'Microsoft.App.environments'
        properties: {
          serviceName: 'Microsoft.App/environments'
        }
      }
    ]
  }
}

// Subnets of one virtual network must be written one at a time
resource privateEndpointSubnet 'Microsoft.Network/virtualNetworks/subnets@2024-05-01' = {
  parent: vnet
  name: privateEndpointSubnetName
  properties: {
    addressPrefix: privateEndpointSubnetPrefix
    networkSecurityGroup: {
      id: privateEndpointNsg.id
    }
    privateEndpointNetworkPolicies: 'Enabled'
    defaultOutboundAccess: false
  }
  dependsOn: [
    containerAppsSubnet
  ]
}

output containerAppsSubnetId string = containerAppsSubnet.id
output privateEndpointSubnetId string = privateEndpointSubnet.id
