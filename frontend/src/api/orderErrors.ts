/** Account security refusals (docs/decisions/accounts.md): a rejected order's code, or a 403's
 * `code` on the internal and party/account writes. `explain` (api/client) uses them too. */
export const ACCOUNT_SECURITY_ERRORS: Record<string, string> = {
  pinRequired: 'Ask the customer for their account PIN and enter it in the Account PIN field.',
  pinInvalid: 'The account PIN is wrong. Repeated wrong PINs lock the verification.',
  pinNotSet:
    'The customer has no account PIN yet. Set one on the subscriber card’s Security tab first.',
  pinLocked:
    'Too many wrong account PINs: verification is locked for a while. Try later or reset the PIN.',
  simSwapLocked:
    'This line has a SIM swap lock. Clear it on the subscriber card’s Security tab first.',
  portOutLocked:
    'This line has a port-out lock. Clear it on the subscriber card’s Security tab first.',
};

/** Operator explanations for every TMF622 business refusal. Unknown codes retain the server reason. */
export const ORDER_ERRORS: Record<string, string> = {
  ...ACCOUNT_SECURITY_ERRORS,
  accountNotActive: 'The billing account must be active for this order.',
  addOnParentNotActive: 'The plan has no paid period running today. Renew it first.',
  addOnParentNotPlan: 'Choose a plan product for the add-on, not another add-on.',
  addOnParentRequired: 'Choose the plan product this add-on is for.',
  addOnParentUnknown: "The plan product is not one of this billing account's products.",
  billingAccountMismatch: 'Choose a product from the same billing account as the order.',
  bundleCardinality: 'Choose a number of members within the limits the bundle allows.',
  bundleChangeAlone: 'Submit a separate order for each prepaid bundle change.',
  bundleCycle: 'This bundle includes itself through its members. Fix the offering in the catalog.',
  bundleEmpty: 'This bundle offering names no member offerings. Fix it in the catalog.',
  bundleGroupCardinality: 'Choose a number of members within the limits of the choice group.',
  bundleMember: 'Include member changes as items nested under their bundle.',
  bundleMemberKind:
    'On a prepaid account a bundle and its members must be plans, not add-ons or pay-as-you-go lines. Fix the offering in the catalog.',
  bundleNotPaid: 'Choose a date within the bundle’s paid period for the member change.',
  bundleOfferingNotIncluded: 'That member offering is not part of this bundle.',
  bundleOfferingUnknown: 'A member offering of this bundle is not for sale. Fix it in the catalog.',
  bundleOptionInvalid: "The bundle's member limits are invalid. Fix them in the catalog.",
  bundleSuspended: 'Resume the bundle before changing its members.',
  combinedChangeUnavailable: 'Change the offering and subscriber number in separate orders.',
  deviceChangeAlone: 'Change the device in an order item of its own, changing nothing else.',
  deviceIncompatible: 'The device does not work on the network. Use another device.',
  deviceNotApplicable: 'A device is recorded on prepaid network lines only.',
  e911AddressRequired:
    'A Wi-Fi calling line needs an E911 address: send one, or set the service address on the billing account.',
  e911ChangeAlone: 'Change the E911 address in an order of its own, changing nothing else.',
  e911NotApplicable: 'An E911 address is recorded on prepaid network lines only.',
  imsiNotRequired: 'This product does not require an IMSI.',
  imsiRequired: 'Choose exactly one IMSI.',
  imsiUnavailable: 'This IMSI is unavailable (unknown, locked or in use). Choose another.',
  insufficientFunds: 'Top up the account before placing this order.',
  invalidImei: 'The IMEI must be 15 digits with a correct check digit.',
  mixedOfferingKinds: 'Order plans, add-on packs and pay-as-you-go lines separately.',
  networkOrderOpen:
    'Another order for this product is waiting for the network. Wait for its answer, or cancel that order.',
  noOneTimePrice: 'This add-on has no one-time price in the account currency on this date.',
  noRecurringPrice: 'No recurring price is available in the account currency on this date.',
  numberNotRequired: 'This product does not require a subscriber number.',
  numberRequired: 'Choose exactly one subscriber number.',
  numberRequirementDiffers:
    'Choose an offering with the same subscriber number requirement as this product.',
  numberUnavailable: 'This subscriber number is unavailable. Choose another number.',
  offeringChangeNotAtRenewal:
    'Choose a date from today to the prepaid product’s paid-through date for the offering change.',
  offeringChangePending:
    'Another order already changes this prepaid offering. Undo that change first.',
  offeringNotSellable: 'This offering is no longer available for sale.',
  offeringNotValid: 'This offering is not valid on the selected date.',
  offeringUnchanged: 'The product already uses this offering on the selected date.',
  openDeleteItem: 'Another order already ends this product. Undo that order first.',
  openModifyItem: 'Another order already changes this product. Undo that change first.',
  prepaidLifecycleUnavailable: 'This combination of changes is unavailable for prepaid products.',
  prepaidOnly: 'This offering is for prepaid accounts only.',
  priceEnds: 'The recurring price ends without a successor. Update the catalog first.',
  productAlreadyEnded:
    'The product has ended or has an end scheduled. Undo its end first if available.',
  productNotStarted:
    'The product has not started. Choose its start date or later, or cancel its purchase.',
  productOfOtherAccount: 'This product belongs to another billing account.',
  realizingResourceDuplicate: 'Choose at most one resource of each kind.',
  requestedStartDateInPast: 'Choose today or a later start date.',
  serviceAddressRequired:
    'The billing account needs a service address before a prepaid line can be activated.',
  simSwapAlone:
    'Swap the SIM of a network line in an order of its own: change only the IMSI, nothing else.',
  simUnavailable: 'No SIM of the chosen type is in stock. Import SIMs or choose another type.',
  startNotToday: 'Add-ons and pay-as-you-go lines start today.',
  statusUnchanged: 'The product already has the requested status.',
  termNotOnPrepaid: 'Commitment terms are for postpaid accounts. Choose an offering without one.',
  termRequired: 'This offering has several commitment terms. Choose one.',
  termUnknown: "The chosen commitment term is not one of the offering's terms.",
  terminationInPeriod:
    'The product ends in this billing period. Undo its end or choose an earlier period.',
};

export type OrderError = { code?: string; reason?: string };

export function orderRefusal(errors: readonly OrderError[], state = 'rejected') {
  return {
    problem:
      errors
        .map(
          ({ code, reason }) => (code && ORDER_ERRORS[code]) || reason || 'The order was refused.',
        )
        .join(' ') || `The order was ${state}.`,
    code:
      errors
        .map(({ code }) => code)
        .filter(Boolean)
        .join(', ') || undefined,
  };
}
