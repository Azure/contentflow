// Workload (spoke) virtual network.
// Private mode: Container Apps infrastructure subnet + private endpoint subnet.
// Basic mode with zone redundancy: Container Apps infrastructure subnet only (the environment stays external).

@description('Virtual network name')
param vnetName string

@description('Location for the network resources')
param location string = resourceGroup().location

@description('Address space of the virtual network')
param addressPrefix string

@description('Name of the Container Apps environment infrastructure subnet')
param containerAppsSubnetName string

@description('Address prefix of the Container Apps subnet (workload profiles environments need at least a /27)')
param containerAppsSubnetPrefix string

@description('Create the private endpoint subnet')
param createPrivateEndpointSubnet bool = true

@description('Name of the private endpoint subnet')
param privateEndpointSubnetName string = ''

@description('Address prefix of the private endpoint subnet')
param privateEndpointSubnetPrefix string = ''

@description('Custom DNS servers for the virtual network (for example the hub DNS resolver). Empty uses Azure DNS.')
param dnsServers string[] = []

@description('Next-hop IP address (hub firewall) for egress from the Container Apps subnet. Empty uses the platform-managed egress.')
param egressNextHopIp string = ''

@description('Tags for resources')
param tags object = {}

resource containerAppsNsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: 'nsg-${vnetName}-${containerAppsSubnetName}'
  location: location
  tags: tags
  properties: {
    securityRules: []
  }
}

resource privateEndpointNsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = if (createPrivateEndpointSubnet) {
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

var containerAppsSubnet = {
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

var privateEndpointSubnet = {
  name: privateEndpointSubnetName
  properties: {
    addressPrefix: privateEndpointSubnetPrefix
    networkSecurityGroup: {
      id: privateEndpointNsg.id
    }
    privateEndpointNetworkPolicies: 'Enabled'
    defaultOutboundAccess: false
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: vnetName
  location: location
  tags: tags
  properties: {
    addressSpace: {
      addressPrefixes: [addressPrefix]
    }
    dhcpOptions: empty(dnsServers) ? null : {
      dnsServers: dnsServers
    }
    subnets: concat([containerAppsSubnet], createPrivateEndpointSubnet ? [privateEndpointSubnet] : [])
  }
}

output vnetId string = vnet.id
output vnetName string = vnet.name
output containerAppsSubnetId string = '${vnet.id}/subnets/${containerAppsSubnetName}'
output privateEndpointSubnetId string = createPrivateEndpointSubnet ? '${vnet.id}/subnets/${privateEndpointSubnetName}' : ''
