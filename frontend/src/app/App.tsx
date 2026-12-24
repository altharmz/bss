import { useEffect } from 'react';
import { WriteLockProvider } from '../api/WriteLock';
import { getJson } from '../api/client';
import { useResource } from '../api/useResource';
import { NotFoundScreen } from '../screens/placeholders';
import { ErrorBlock } from '../ui/states';
import { PageHeader, Panel, ToastProvider } from '../ui/kit';
// screens.css stays in the entry, before ui.css, as when every screen was imported here: the
// cascade between the two depends on that order (#710), and a screen chunk must not move it.
import '../screens/screens.css';
import '../ui/ui.css';
import {
  CrumbsProvider,
  NavVersionProvider,
  SystemContextProvider,
  useSetCrumbs,
  type SystemContext,
} from './context';
import { RouterProvider, useRouter, type Route } from './router';
import { Shell } from './Shell';
import { isAdminRoute } from './nav';
import { lazyScreen } from './lazyScreen';
import { SessionGate, useSession } from './session';

// Each screen is its own chunk, fetched when its route first opens (#710,
// docs/decisions/frontend.md "Screens load on demand"); the sign-in page, the shell and the
// not-found screen stay in the entry. The Suspense fallback is the shell's (ScreenBoundary).
const UiKitScreen = lazyScreen(() => import('../screens/UiKit').then((m) => m.UiKitScreen));
const BillingRunsScreen = lazyScreen(() =>
  import('../screens/BillingRuns').then((m) => m.BillingRunsScreen),
);
const OrdersScreen = lazyScreen(() => import('../screens/Orders').then((m) => m.OrdersScreen));
const ProductsScreen = lazyScreen(() =>
  import('../screens/Products').then((m) => m.ProductsScreen),
);
const ProductPageScreen = lazyScreen(() =>
  import('../screens/ProductPage').then((m) => m.ProductPageScreen),
);
const PrepaidCommandsScreen = lazyScreen(() =>
  import('../screens/PrepaidCommands').then((m) => m.PrepaidCommandsScreen),
);
const CatalogScreen = lazyScreen(() => import('../screens/Catalog').then((m) => m.CatalogScreen));
const PaymentsScreen = lazyScreen(() =>
  import('../screens/Payments').then((m) => m.PaymentsScreen),
);
const DunningScreen = lazyScreen(() => import('../screens/Dunning').then((m) => m.DunningScreen));
const BalancesScreen = lazyScreen(() =>
  import('../screens/Balances').then((m) => m.BalancesScreen),
);
const BillsScreen = lazyScreen(() => import('../screens/GlobalBills').then((m) => m.BillsScreen));
const CustomersScreen = lazyScreen(() =>
  import('../screens/Customers').then((m) => m.CustomersScreen),
);
const PartiesScreen = lazyScreen(() => import('../screens/Parties').then((m) => m.PartiesScreen));
const PartyRolesScreen = lazyScreen(() =>
  import('../screens/PartyRoles').then((m) => m.PartyRolesScreen),
);
const SettingsScreen = lazyScreen(() =>
  import('../screens/Settings').then((m) => m.SettingsScreen),
);
const FinancialAccountsScreen = lazyScreen(() =>
  import('../screens/FinancialAccounts').then((m) => m.FinancialAccountsScreen),
);
const SubscriberCardScreen = lazyScreen(() =>
  import('../screens/subscriber/SubscriberCard').then((m) => m.SubscriberCardScreen),
);
const SubscribersScreen = lazyScreen(() =>
  import('../screens/Subscribers').then((m) => m.SubscribersScreen),
);
const LoggingSettingsScreen = lazyScreen(() =>
  import('../screens/LoggingSettings').then((m) => m.LoggingSettingsScreen),
);
const UsersScreen = lazyScreen(() => import('../screens/Users').then((m) => m.UsersScreen));
const IntegrationsScreen = lazyScreen(() =>
  import('../screens/Integrations').then((m) => m.IntegrationsScreen),
);
const NumbersScreen = lazyScreen(() => import('../screens/Numbers').then((m) => m.NumbersScreen));
const SimsScreen = lazyScreen(() => import('../screens/Sims').then((m) => m.SimsScreen));
const PortRequestsScreen = lazyScreen(() =>
  import('../screens/PortRequests').then((m) => m.PortRequestsScreen),
);
const ReportsScreen = lazyScreen(() => import('../screens/Reports').then((m) => m.ReportsScreen));
const WholesaleInvoiceScreen = lazyScreen(() =>
  import('../screens/Wholesale').then((m) => m.WholesaleInvoiceScreen),
);
const WholesaleScreen = lazyScreen(() =>
  import('../screens/Wholesale').then((m) => m.WholesaleScreen),
);

// The chunk each route renders, fetched as soon as the route opens (PreloadScreen).
const ROUTE_SCREENS: Partial<Record<Route['name'], { preload: () => Promise<unknown> }>> = {
  uiKit: UiKitScreen,
  numbers: NumbersScreen,
  sims: SimsScreen,
  ports: PortRequestsScreen,
  users: UsersScreen,
  integrations: IntegrationsScreen,
  subscribers: SubscribersScreen,
  subscriber: SubscriberCardScreen,
  product: ProductPageScreen,
  catalog: CatalogScreen,
  orders: OrdersScreen,
  products: ProductsScreen,
  billingRuns: BillingRunsScreen,
  prepaidCommands: PrepaidCommandsScreen,
  financialAccounts: FinancialAccountsScreen,
  parties: PartiesScreen,
  partyRoles: PartyRolesScreen,
  customers: CustomersScreen,
  settings: SettingsScreen,
  logging: LoggingSettingsScreen,
  payments: PaymentsScreen,
  dunning: DunningScreen,
  bills: BillsScreen,
  wholesale: WholesaleScreen, // the invoice page is in the same chunk
  balances: BalancesScreen,
  reports: ReportsScreen,
};

/** Starts the open route's chunk beside the session and context reads (#710); renders nothing. */
function PreloadScreen() {
  const { route } = useRouter();
  useEffect(() => {
    // a failure surfaces when the screen renders (its lazy load awaits the same promise)
    ROUTE_SCREENS[route.name]?.preload().catch(() => undefined);
  }, [route.name]);
  return null;
}

const CONTEXT = '/internal/v1/context';

/** A System screen (admin-only in nav.ts, #467) opened by a `user`: the server refuses its
 * endpoints too (docs/decisions/users.md U4). */
function NotAllowedScreen() {
  useSetCrumbs([{ label: 'Not allowed' }], 'notAllowed');
  return (
    <div className="bss-screen" data-ui="ui.system.denied">
      <PageHeader title="Not allowed" />
      <p className="bss-not-found">Only administrators can open the System screens.</p>
    </div>
  );
}

function Screen() {
  const { route } = useRouter();
  const session = useSession();
  // Users says it in its own words (ui.users.denied)
  if (isAdminRoute(route.name) && route.name !== 'users' && session?.role !== 'admin') {
    return <NotAllowedScreen />;
  }
  switch (route.name) {
    case 'uiKit':
      return <UiKitScreen />;
    case 'numbers':
      return <NumbersScreen />;
    case 'sims':
      return <SimsScreen />;
    case 'ports':
      return <PortRequestsScreen />;
    case 'users':
      return <UsersScreen />;
    case 'integrations':
      return <IntegrationsScreen />;
    case 'signIn':
    case 'password':
      // SessionGate shows its own sign-in and password forms there and never renders the screen
      /* v8 ignore next -- @preserve unreachable: SessionGate owns the signIn and password routes */
      return null;
    case 'subscribers':
      return <SubscribersScreen />;
    case 'subscriber':
      return <SubscriberCardScreen key={route.accountId} accountId={route.accountId} />;
    case 'product':
      return <ProductPageScreen key={route.productId} productId={route.productId} />;
    case 'catalog':
      return <CatalogScreen />;
    case 'orders':
      return <OrdersScreen />;
    case 'products':
      return <ProductsScreen />;
    case 'billingRuns':
      return <BillingRunsScreen />;
    case 'prepaidCommands':
      return <PrepaidCommandsScreen />;
    case 'financialAccounts':
      return <FinancialAccountsScreen />;
    case 'parties':
      return <PartiesScreen />;
    case 'partyRoles':
      return <PartyRolesScreen />;
    case 'customers':
      return <CustomersScreen />;
    case 'settings':
      return <SettingsScreen tab={route.tab} />;
    case 'logging':
      return <LoggingSettingsScreen />;
    case 'payments':
      return <PaymentsScreen />;
    case 'dunning':
      return <DunningScreen />;
    case 'bills':
      return <BillsScreen />;
    case 'wholesale':
      return route.invoiceId === undefined ? (
        <WholesaleScreen />
      ) : (
        <WholesaleInvoiceScreen key={route.invoiceId} id={route.invoiceId} />
      );
    case 'balances':
      return <BalancesScreen />;
    case 'reports':
      return <ReportsScreen />;
    case 'notFound':
      return <NotFoundScreen path={route.path} />;
  }
}

/** The business date and time zone come first: no screen can show a date without them. */
function Root() {
  const context = useResource(CONTEXT, (signal) => getJson<SystemContext>(CONTEXT, signal));
  return (
    <Shell context={context.status === 'ok' ? context.data : null}>
      {context.status === 'error' && (
        <Panel>
          <ErrorBlock
            title="Failed to load the business date"
            error={context.error}
            onRetry={context.retry}
          />
        </Panel>
      )}
      {context.status === 'ok' && (
        <SystemContextProvider value={context.data}>
          <Screen />
        </SystemContextProvider>
      )}
    </Shell>
  );
}

export function App() {
  return (
    <RouterProvider>
      <PreloadScreen />
      <CrumbsProvider>
        <NavVersionProvider>
          <WriteLockProvider>
            <ToastProvider>
              <SessionGate>
                <Root />
              </SessionGate>
            </ToastProvider>
          </WriteLockProvider>
        </NavVersionProvider>
      </CrumbsProvider>
    </RouterProvider>
  );
}
