// Private DNS for an internal Container Apps environment: <default domain> and *.<default domain>
// resolve to the environment's internal load balancer IP.

@description('Default domain of the Container Apps environment')
param defaultDomain string

@description('Static (internal load balancer) IP of the Container Apps environment')
param staticIp string

@description('Virtual networks that resolve the environment\'s apps')
param vnetIds string[]

@description('Tags for resources')
param tags object = {}

resource zone 'Microsoft.Network/privateDnsZones@2024-06-01' = {
  name: defaultDomain
  location: 'global'
  tags: tags
}

resource wildcardRecord 'Microsoft.Network/privateDnsZones/A@2024-06-01' = {
  parent: zone
  name: '*'
  properties: {
    ttl: 300
    aRecords: [
      {
        ipv4Address: staticIp
      }
    ]
  }
}

resource apexRecord 'Microsoft.Network/privateDnsZones/A@2024-06-01' = {
  parent: zone
  name: '@'
  properties: {
    ttl: 300
    aRecords: [
      {
        ipv4Address: staticIp
      }
    ]
  }
}

resource vnetLinks 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = [
  for vnetId in vnetIds: {
    parent: zone
    name: 'link-${last(split(vnetId, '/'))}-${take(uniqueString(vnetId), 6)}'
    location: 'global'
    tags: tags
    properties: {
      registrationEnabled: false
      virtualNetwork: {
        id: vnetId
      }
    }
  }
]

output zoneId string = zone.id
