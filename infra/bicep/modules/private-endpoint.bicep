// Private endpoint with its private DNS zone group.

@description('Private endpoint name')
param name string

@description('Location (must match the subnet\'s virtual network)')
param location string = resourceGroup().location

@description('Subnet for the private endpoint')
param subnetId string

@description('Resource ID of the target resource')
param privateLinkServiceId string

@description('Target sub-resource (group ID), e.g. blob, queue, Sql, vault, registry, configurationStores')
param groupId string

@description('Private DNS zones that receive the endpoint\'s A records')
param privateDnsZoneIds string[] = []

@description('Tags for resources')
param tags object = {}

resource privateEndpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    subnet: {
      id: subnetId
    }
    customNetworkInterfaceName: '${name}-nic'
    privateLinkServiceConnections: [
      {
        name: name
        properties: {
          privateLinkServiceId: privateLinkServiceId
          groupIds: [groupId]
        }
      }
    ]
  }
}

resource dnsZoneGroup 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = if (!empty(privateDnsZoneIds)) {
  parent: privateEndpoint
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [
      for zoneId in privateDnsZoneIds: {
        name: replace(last(split(zoneId, '/')), '.', '-')
        properties: {
          privateDnsZoneId: zoneId
        }
      }
    ]
  }
}

output resourceId string = privateEndpoint.id
