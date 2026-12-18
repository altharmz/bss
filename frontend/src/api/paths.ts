// The API paths the hand-written modules share.

export const PATHS = {
  accounts: '/tmf-api/accountManagement/v5/billingAccount',
  financialAccounts: '/tmf-api/accountManagement/v5/financialAccount',
  partyAccounts: '/tmf-api/accountManagement/v5/partyAccount',
  settlementAccounts: '/tmf-api/accountManagement/v5/settlementAccount',
  customers: '/tmf-api/customer/v5/customer',
  products: '/tmf-api/productInventory/v5/product',
  offerings: '/tmf-api/productCatalogManagement/v5/productOffering',
  specifications: '/tmf-api/productCatalogManagement/v5/productSpecification',
  prices: '/tmf-api/productCatalogManagement/v5/productOfferingPrice',
  categories: '/tmf-api/productCatalogManagement/v5/category',
  orders: '/tmf-api/productOrderingManagement/v5/productOrder',
  cancellations: '/tmf-api/productOrderingManagement/v5/cancelProductOrder',
  internal: '/internal/v1/billingAccount',
  runs: '/internal/v1/billingRun',
  subscribers: '/internal/v1/subscriber',
  buckets: '/tmf-api/prepayBalanceManagement/v4/bucket',
  topups: '/tmf-api/prepayBalanceManagement/v4/topupBalance',
  adjustments: '/tmf-api/prepayBalanceManagement/v4/adjustBalance',
  reservations: '/tmf-api/prepayBalanceManagement/v4/reserveBalance',
};
