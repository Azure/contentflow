// Peering from a virtual network in this module's resource group to a remote virtual network.

@description('Name of the local virtual network')
param localVnetName string

@description('Resource ID of the remote virtual network')
param remoteVnetId string

@description('Name of the peering')
param peeringName string

@description('Let the remote network use this network\'s gateway (set on the hub side)')
param allowGatewayTransit bool = false

@description('Use the remote network\'s gateway (set on the spoke side when the hub has a VPN/ExpressRoute gateway)')
param useRemoteGateways bool = false

resource localVnet 'Microsoft.Network/virtualNetworks@2024-05-01' existing = {
  name: localVnetName
}

resource peering 'Microsoft.Network/virtualNetworks/virtualNetworkPeerings@2024-05-01' = {
  parent: localVnet
  name: peeringName
  properties: {
    remoteVirtualNetwork: {
      id: remoteVnetId
    }
    allowVirtualNetworkAccess: true
    allowForwardedTraffic: true
    allowGatewayTransit: allowGatewayTransit
    useRemoteGateways: useRemoteGateways
  }
}

output peeringId string = peering.id
